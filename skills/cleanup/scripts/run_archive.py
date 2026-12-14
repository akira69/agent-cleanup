"""Opt-in archiving of completed agent runs on a mounted volume."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path


def reparse(path):
    try:
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class Stream(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", ctypes.c_wchar * 296)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    first = kernel.FindFirstStreamW
    first.restype = wintypes.HANDLE


def plain_streams(path):
    """Tar cannot represent named NTFS streams. Refuse unknown results too."""
    data = Stream()
    handle = first(str(path), 0, ctypes.byref(data), 0)
    if handle == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error() == 38 and path.is_dir()  # ERROR_HANDLE_EOF
    try:
        return (data.name == "::$DATA"
                and not kernel.FindNextStreamW(wintypes.HANDLE(handle), ctypes.byref(data))
                and ctypes.get_last_error() == 38)
    finally:
        kernel.FindClose(wintypes.HANDLE(handle))


def windows_idle(path, *, archiving=False):
    """Probe each file and directory, including working directories. Fail closed."""
    import _winapi

    # BACKUP_SEMANTICS opens directories, OPEN_REPARSE_POINT avoids following links.
    flags = 0x02000000 | 0x00200000
    stack = [path]
    try:
        if any(reparse(parent) for parent in path.absolute().parents):
            return False
        while stack:
            current = stack.pop()
            if reparse(current) or (archiving and not plain_streams(current)):
                return False
            handle = _winapi.CreateFile(str(current), _winapi.GENERIC_READ, 0, 0,
                                        _winapi.OPEN_EXISTING, flags, 0)
            _winapi.CloseHandle(handle)
            if current.is_dir():
                stack.extend(current.iterdir())
    except OSError:
        return False
    return True


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * 1024 * 1024):
            result.update(block)
    return result.hexdigest()


def inspect_runs(root):
    """Inventory one effort. Links pin their owner and any referenced sibling."""
    device = root.stat().st_dev
    runs = {}
    pinned = set()
    if any((parent / ".git").exists() for parent in (root, *root.parents)):
        tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "."],
                                 capture_output=True, check=True, timeout=60)
        for name in tracked.stdout.split(b"\0"):
            if name:
                pinned.add(root / os.fsdecode(name).split("/")[0])
    for run in sorted(root.iterdir()):
        if run.is_symlink() or (os.name == "nt" and reparse(run)):
            pinned.add(run.resolve())
            continue
        if not run.is_dir() or run.is_mount():
            continue
        entries = {}
        stack = [run]
        while stack:
            path = stack.pop()
            info = path.lstat()
            if path.name == ".git":
                pinned.add(run)
                continue
            if path.name in {".keep", ".active"} or path.suffix.lower() in {".app", ".photoslibrary"}:
                pinned.add(run)
            if path.is_symlink() or (os.name == "nt" and reparse(path)):
                pinned.add(run)
                pinned.add(path.resolve())
                continue
            if info.st_dev != device:
                pinned.add(run)
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.extend(path.iterdir())
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                pinned.add(run)
                continue
            elif sys.platform == "darwin":
                # tarfile only stores the data fork. Propagate access errors.
                try:
                    if (path / "..namedfork/rsrc").stat().st_size:
                        pinned.add(run)
                except FileNotFoundError:
                    pass
            entries[path] = (info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_size)
        ready = run / ".archive-ready"
        if ready in entries and ready.is_file() and ready.stat().st_size == 0 and not run.name.startswith("."):
            runs[run] = entries
    return {run: entries for run, entries in runs.items()
            if not any(run == target or run in target.parents for target in pinned)}


def candidates(root, days, keep):
    runs = inspect_runs(root)
    newest = {run: max(entry[0] for entry in entries.values()) for run, entries in runs.items()}
    cutoff = time.time_ns() - days * 86400 * 10**9
    ordered = sorted(runs, key=newest.get, reverse=True)
    return {run: runs[run] for run in ordered[keep:] if newest[run] < cutoff}


def idle(run):
    # An inaccessible process table must never be interpreted as an idle run.
    if os.name == "nt":
        return windows_idle(run, archiving=True)
    result = subprocess.run(["lsof", "-nP", "-Fn", "+D", str(run)],
                            capture_output=True, timeout=120, check=False)
    return result.returncode == 1 and not result.stdout and not result.stderr


def volume(destination):
    if os.name == "nt":
        # resolve() expands a mapped drive to its UNC share. Pin the share and folder.
        resolved = destination.resolve(strict=True)
        mount = Path(resolved.anchor)
        info = resolved.stat()
        if (not resolved.drive.startswith("\\\\") or mount == resolved or not resolved.is_dir()
                or not info.st_ino or mount.stat().st_dev != info.st_dev):
            raise ValueError("Choose a dedicated folder on a mapped drive or UNC share")
        return mount, info.st_dev, info.st_ino
    mount = next((p for p in (destination, *destination.parents) if p.is_mount()), None)
    if mount is None or mount == Path("/") or mount.stat().st_dev != destination.stat().st_dev:
        raise ValueError("Archive destination must be on a mounted volume")
    return mount, mount.stat().st_dev, destination.stat().st_ino


def store(run, entries, destination, identity):
    """Write a fresh receipt only after reading the published archive back."""
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / "run.tar.gz"
        with tarfile.open(package, "w:gz", compresslevel=3) as archive:
            for path in sorted(entries):
                archive.add(path, arcname=path.relative_to(run.parent).as_posix(), recursive=False)
        expected = digest(package)
        if volume(destination) != identity:
            raise ValueError("Archive volume changed")
        if os.name == "nt":
            # Inherit the dedicated share's ACL. Some SMB servers reject a custom 0700 ACL.
            folder = destination / (time.strftime("%Y-%m-%d-") + uuid.uuid4().hex)
            folder.mkdir()
        else:
            folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y-%m-%d-"), dir=destination))
        remote = folder / package.name
        with remote.open("xb") as out, package.open("rb") as source:
            shutil.copyfileobj(source, out, 4 * 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if digest(remote) != expected:
            raise ValueError(f"Checksum mismatch at {remote}")
        receipt = {"source": str(run), "archive": str(remote), "sha256": expected}
        manifest = folder / "receipt.json"
        with manifest.open("x") as stream:
            json.dump(receipt, stream, indent=2)
        if json.loads(manifest.read_text()) != receipt:
            raise ValueError(f"Unreadable receipt at {manifest}")
        return remote


def remove_verified(entries):
    # A late addition must survive even if it arrives during cleanup.
    for path in sorted(entries, reverse=True):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            path.rmdir()
        elif entries[path] == (info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_size):
            path.unlink()
        else:
            raise ValueError(f"Source changed during cleanup at {path}")


def command(opts):
    try:
        root = opts.runs.resolve(strict=True)
        if (opts.days < 7 or opts.keep < 2 or opts.runs.is_symlink() or root.is_mount()
                or (os.name == "nt" and reparse(opts.runs))):
            raise ValueError("Use a real run directory and retain at least seven days and two eligible runs")
        plan = candidates(root, opts.days, opts.keep)
        if not opts.move:
            for run in plan:
                print("CANDIDATE", run)
            print(f"{len(plan)} candidate(s). Move checks open files and the destination.")
            return 0
        destination = opts.destination.resolve(strict=True)
        identity = volume(destination)
        if destination == root or root in destination.parents or root.stat().st_dev == identity[1]:
            raise ValueError("Choose a separate archive volume")
        for run, entries in plan.items():
            if not idle(run) or candidates(root, opts.days, opts.keep).get(run) != entries:
                print("SKIP", run)
                continue
            remote = store(run, entries, destination, identity)
            print("VERIFIED", remote)
            receipt = json.loads((remote.parent / "receipt.json").read_text())
            if (receipt != {"source": str(run), "archive": str(remote), "sha256": digest(remote)}
                    or volume(destination) != identity):
                raise ValueError("Archive or receipt changed before removal")
            if (volume(destination) != identity or not remote.is_file() or not idle(run)
                    or candidates(root, opts.days, opts.keep).get(run) != entries):
                print("RETAINED", run)
                continue
            remove_verified(entries)
            print("MOVED", run)
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"Archive stopped: {error}")
        return 1
