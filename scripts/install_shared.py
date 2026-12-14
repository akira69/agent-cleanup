"""Install one maintained Codex skill and link it into Copilot on POSIX."""
import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "skills/cleanup"
FILES = ("SKILL.md", "scripts/run_archive.py", "scripts/agent_cleanup.py")
CODEX = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "skills/cleanup"
LINK = Path.home() / ".copilot/skills/cleanup"
RECORD = CODEX.parent / ".cleanup-install.json"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install(unlink=False):
    if LINK.is_symlink() and LINK.readlink() == CODEX.absolute():
        if unlink:
            LINK.unlink()
            return
    elif LINK.exists() or LINK.is_symlink():
        raise SystemExit(f"Existing Copilot customization at {LINK}, leaving it alone")
    elif unlink:
        return
    if CODEX.is_symlink() or (CODEX / "scripts").is_symlink() or RECORD.is_symlink():
        raise SystemExit("Review linked Codex installation manually")
    previous = json.loads(RECORD.read_text()) if RECORD.exists() else {}
    wanted = {name: digest(SOURCE / name) for name in FILES}
    updates = []
    for name in FILES:
        target = CODEX / name
        if target.is_symlink():
            raise SystemExit(f"Refusing linked file {target}")
        if target.exists():
            current = digest(target)
            if current == wanted[name]:
                continue
            if current != previous.get(name):
                raise SystemExit(f"Local changes at {target}, reconcile before installing")
        updates.append(name)
    (CODEX / "scripts").mkdir(parents=True, exist_ok=True)
    LINK.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CODEX.parent) as tmp:
        for name in updates:
            staged = Path(tmp) / Path(name).name
            shutil.copy2(SOURCE / name, staged)
            staged.replace(CODEX / name)
        if previous != wanted:
            record = Path(tmp) / "record"
            record.write_text(json.dumps(wanted))
            record.replace(RECORD)
    if not LINK.is_symlink():
        LINK.symlink_to(CODEX.absolute(), target_is_directory=True)
    print(f"{LINK} -> {CODEX} ({len(updates)} updated)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unlink", action="store_true", help="remove only our Copilot link")
    install(parser.parse_args().unlink)
