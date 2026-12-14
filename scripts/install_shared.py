"""Install the cleanup skill for selected clients. Default to existing Codex and Copilot homes."""
import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "skills/cleanup"
FILES = ("SKILL.md", "scripts/run_archive.py", "scripts/agent_cleanup.py")
HOMES = {
    "codex": Path(os.getenv("CODEX_HOME") or "~/.codex").expanduser().absolute(),
    "copilot": Path(os.getenv("COPILOT_HOME") or "~/.copilot").expanduser().absolute(),
    "claude": Path.home() / ".claude",
    "agents": Path.home() / ".agents",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def linked(path):
    return path.is_symlink() or (os.name == "nt" and path.is_junction())


def prepare(root, wanted):
    record = root.parent / ".cleanup-install.json"
    for path in (root.parent, root, root / "scripts", record):
        if linked(path):
            raise SystemExit(f"Review linked installation manually at {path}")
    previous = json.loads(record.read_text()) if record.exists() else {}
    updates = []
    for name in FILES:
        target = root / name
        if linked(target):
            raise SystemExit(f"Refusing linked file {target}")
        if target.exists():
            current = digest(target)
            if current == wanted[name]:
                continue
            if current != previous.get(name):
                raise SystemExit(f"Local changes at {target}, reconcile before installing")
        updates.append(name)
    return root, updates, record, previous


def install(agent, unlink):
    codex = HOMES["codex"] / "skills/cleanup"
    copilot = HOMES["copilot"] / "skills/cleanup"
    if (unlink or agent in (None, "both", "copilot")) and linked(copilot.parent):
        raise SystemExit(f"Review linked installation manually at {copilot.parent}")
    shared = copilot.is_symlink() and copilot.readlink() == codex
    if unlink:
        if shared:
            copilot.unlink()
        elif os.path.lexists(copilot):
            raise SystemExit(f"Leaving independent Copilot installation at {copilot} alone")
        return
    if not agent:
        present = [name for name in ("codex", "copilot") if HOMES[name].is_dir()]
        if not present:
            raise SystemExit("No Codex or Copilot home found. Choose --agent explicitly.")
        agent = "both" if len(present) == 2 else present[0]
    make_link = False
    if agent == "both":
        roots = [codex]
        if codex != copilot and not shared:
            if os.name == "nt" or (copilot.parent / ".cleanup-install.json").is_file():
                roots.append(copilot)
            elif os.path.lexists(copilot):
                raise SystemExit(f"Existing Copilot customization at {copilot}, leaving it alone")
            else:
                make_link = True
    else:
        roots = [HOMES[agent] / "skills/cleanup"]
    wanted = {name: digest(SOURCE / name) for name in FILES}
    # Check both destinations for local edits before updating either.
    plans = [prepare(root, wanted) for root in roots]
    for root, updates, record, previous in plans:
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
            for name in updates:
                staged = Path(tmp) / Path(name).name
                shutil.copy2(SOURCE / name, staged)
                staged.replace(root / name)
            if previous != wanted:
                staged = Path(tmp) / "record"
                staged.write_text(json.dumps(wanted))
                staged.replace(record)
        print(f"{root} ({len(updates)} updated)")
    if make_link:
        copilot.parent.mkdir(parents=True, exist_ok=True)
        copilot.symlink_to(codex, target_is_directory=True)
        print(f"{copilot} -> {codex}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--agent", choices=[*HOMES, "both"], help="both selects Codex and Copilot")
    mode.add_argument("--unlink", action="store_true", help="remove only our Copilot link")
    args = parser.parse_args()
    install(args.agent, args.unlink)
