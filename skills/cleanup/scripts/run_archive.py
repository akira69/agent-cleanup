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

TOOLS = {"git", "gh", "du", "lsof", "docker", "npm", "pnpm", "yarn", "bun", "pip3", "uv", "go", "brew"}


def search_path(cwd=None):
    """Never search a relative directory, the current directory or the child's working directory."""
    excluded = {Path.cwd()}
    if cwd:
        excluded.add(Path(os.path.abspath(cwd)))
    absolute = (os.path.normpath(p) for p in os.get_exec_path() if os.path.isabs(p))
    return os.pathsep.join(p for p in absolute if Path(p) not in excluded)


def tool_path(name, search):
    if name not in TOOLS or not search:
        return None
    if os.name == "nt":
        name += ".cmd" if name in {"npm", "pnpm", "yarn"} else ".exe"
    found = shutil.which(name, path=search)
    # Some Windows versions implicitly search the current directory even with an explicit PATH.
    if (found and os.path.isabs(found) and os.path.basename(found) == name
            and os.path.dirname(found) in search.split(os.pathsep)):
        return found
    return None


def run_tool(args, *, cwd=None, timeout=120, check=False, text=False):
    """Launch a known tool. An absolute cache command must still match the discovered program."""
    program = args[0]
    working = args[2] if args[:2] == ["git", "-C"] else cwd
    search = search_path(working)
    name = os.path.basename(program)
    if os.name == "nt":
        name = os.path.splitext(name)[0]
    executable = tool_path(name, search)
    if not executable or program not in (name, executable):
        raise FileNotFoundError(f"Cannot locate approved tool: {program}")
    # Reject aliases too, without probing every PATH entry on each Git call.
    directory = Path(executable).resolve(strict=True).parent
    if directory == Path.cwd().resolve() or (working and directory == Path(working).resolve()):
        raise PermissionError(f"Refusing tool from working directory: {executable}")
    # Ruff cannot infer the allowlist and absolute path check above. Arguments stay separate.
    return subprocess.run(  # noqa: S603
        [executable, *args[1:]], cwd=cwd, env={**os.environ, "PATH": search}, shell=False,
        stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=check,
        encoding="utf-8" if text else None, errors="replace" if text else None,
    )


def reparse(path):
    try:
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def check_windows_path(path):
    """Check the spelling supplied by the caller before resolve() hides junctions."""
    if os.name == "nt":
        path = Path(path).absolute()
        for part in (*reversed(path.parents), path):
            if reparse(part):
                raise ValueError(f"Refusing Windows reparse point or inaccessible path: {part}")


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


def stamp(info):
    return info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_size


def inspect_runs(root, pins=(), watch=None):
    """Inventory one effort. Links pin their owner and any referenced sibling."""
    return inspect_subset(root, sorted(root.iterdir()), pins, watch)


def inspect_subset(root, paths, pins, watch=None):
    device = root.stat().st_dev
    runs = {}
    pinned = set(pins)

    def pin_link(path):
        if not (path.is_symlink() or (os.name == "nt" and reparse(path))):
            return False
        target = path.resolve()
        pinned.add(target)
        if watch is not None:
            watch[path] = target
        return True

    if any((parent / ".git").exists() for parent in (root, *root.parents)):
        tracked = run_tool(["git", "-C", str(root), "ls-files", "-z", "--", "."], check=True, timeout=60)
        for name in tracked.stdout.split(b"\0"):
            if name:
                pinned.add(root / os.fsdecode(name).split("/")[0])
    for run in paths:
        if pin_link(run):
            continue
        if not run.is_dir() or run.is_mount():
            if watch is not None:
                watch[run] = stamp(run.lstat())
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
            if pin_link(path):
                pinned.add(run)
                continue
            if info.st_dev != device:
                pinned.add(run)
                continue
            if stat.S_ISDIR(info.st_mode):
                if watch is not None:
                    watch[path] = stamp(info)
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
            entries[path] = stamp(info)
        ready = run / ".archive-ready"
        if ready in entries and ready.is_file() and ready.stat().st_size == 0 and not run.name.startswith("."):
            runs[run] = entries
    return {run: entries for run, entries in runs.items()
            if not any(run == target or run in target.parents or target in run.parents for target in pinned)}


def candidates(root, days, keep, pins=(), *, watch=None, retained=None):
    runs = inspect_runs(root, pins, watch)
    newest = {run: max(entry[0] for entry in entries.values()) for run, entries in runs.items()}
    cutoff = time.time_ns() - days * 86400 * 10**9
    ordered = sorted(runs, key=newest.get, reverse=True)
    if retained is not None:
        retained.update((run, runs[run]) for run in ordered[:keep])
    return {run: runs[run] for run in ordered[keep:] if newest[run] < cutoff}


def idle(run):
    # An inaccessible process table must never be interpreted as an idle run.
    if os.name == "nt":
        return windows_idle(run, archiving=True)
    result = run_tool(["lsof", "-nP", "-Fn", "+D", str(run)])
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
        return remote, expected


def remove_verified(entries):
    # A late addition must survive even if it arrives during cleanup.
    for path in sorted(entries, reverse=True):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            path.rmdir()
        elif entries[path] == stamp(info):
            path.unlink()
        else:
            raise ValueError(f"Source changed during cleanup at {path}")


def command(opts, protected_paths=None):
    if protected_paths is None:
        from agent_cleanup import protected_paths

    try:
        check_windows_path(opts.runs)
        root = opts.runs.resolve(strict=True)
        if opts.days < 7 or opts.keep < 2 or opts.runs.is_symlink() or root.is_mount():
            raise ValueError("Use a real run directory and retain at least seven days and two eligible runs")
        watch, retained = ({}, {}) if opts.move else (None, None)
        siblings = set(root.iterdir()) if opts.move else None
        plan = candidates(root, opts.days, opts.keep, protected_paths(opts), watch=watch, retained=retained)
        if not opts.move:
            for run in plan:
                print("CANDIDATE", run)
            print(f"{len(plan)} candidate(s). Move checks open files and the destination.")
            return 0
        destination = opts.destination.resolve(strict=True)
        identity = volume(destination)
        if destination == root or root in destination.parents or root.stat().st_dev == identity[1]:
            raise ValueError("Choose a separate archive volume")

        def unchanged(run, entries):
            check_windows_path(opts.runs)
            if not idle(run):
                return False
            expected = {run: entries, **retained}
            return inspect_subset(root, expected, protected_paths(opts)) == expected

        for run, entries in plan.items():
            if not unchanged(run, entries):
                print("SKIP", run)
                continue
            remote, expected = store(run, entries, destination, identity)
            print("VERIFIED", remote)
            published = stamp(remote.lstat())
            if digest(remote) != expected or volume(destination) != identity:
                raise ValueError("Archive or receipt changed before removal")
            # Adding a sibling link changes its containing directory. Existing links
            # can also be redirected through an intermediate target outside this tree.
            if (not unchanged(run, entries) or siblings != set(root.iterdir())
                    or any((p.resolve() if isinstance(old, Path) else stamp(p.lstat())) != old
                           for p, old in watch.items())
                    or volume(destination) != identity):
                print("RETAINED", run)
                continue
            receipt = json.loads((remote.parent / "receipt.json").read_text())
            if (receipt != {"source": str(run), "archive": str(remote), "sha256": expected}
                    or stamp(remote.lstat()) != published or not stat.S_ISREG(remote.lstat().st_mode)):
                raise ValueError("Archive or receipt changed before removal")
            remove_verified(entries)
            siblings.remove(run)
            for path in entries:
                watch.pop(path, None)
            print("MOVED", run)
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"Archive stopped: {error}")
        return 1
