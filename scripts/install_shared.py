"""Install cleanup for one, several or all clients. Default to existing client homes."""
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
    "claude": Path(os.getenv("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser().absolute(),
    "cursor": Path.home() / ".cursor",
    "gemini": Path.home() / ".gemini",
    "opencode": Path(os.getenv("XDG_CONFIG_HOME") or "~/.config").expanduser().absolute() / "opencode",
    "agents": Path.home() / ".agents",
}
CLIENTS = HOMES.keys() - {"agents"}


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


def install(agents, unlink):
    selected = set(agents or ())
    if "all" in selected:
        selected.remove("all")
        selected.update(CLIENTS)
    if "both" in selected:
        selected.remove("both")
        selected.update(("codex", "copilot"))
    if not selected and not unlink:
        selected = {name for name in CLIENTS if HOMES[name].is_dir()}
        if not selected:
            raise SystemExit("No client home found. Choose --agent explicitly.")
    codex = HOMES["codex"] / "skills/cleanup"
    copilot = HOMES["copilot"] / "skills/cleanup"
    if (unlink or "copilot" in selected) and linked(copilot.parent):
        raise SystemExit(f"Review linked installation manually at {copilot.parent}")
    shared = copilot.is_symlink() and copilot.readlink() == codex
    if unlink:
        if shared:
            copilot.unlink()
        elif os.path.lexists(copilot):
            raise SystemExit(f"Leaving independent Copilot installation at {copilot} alone")
        return
    roots = {HOMES[name] / "skills/cleanup" for name in selected}
    make_link = False
    if {"codex", "copilot"} <= selected and codex != copilot:
        if shared:
            roots.remove(copilot)
        elif os.name != "nt" and not (copilot.parent / ".cleanup-install.json").is_file():
            if os.path.lexists(copilot):
                raise SystemExit(f"Existing Copilot customization at {copilot}, leaving it alone")
            roots.remove(copilot)
            make_link = True
    wanted = {name: digest(SOURCE / name) for name in FILES}
    # Check every destination for local edits before updating any.
    plans = [prepare(root, wanted) for root in sorted(roots)]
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
    mode.add_argument("--agent", action="append", choices=[*HOMES, "both", "all"],
                      help="repeat to combine clients, both selects Codex and Copilot, all selects six clients")
    mode.add_argument("--unlink", action="store_true", help="remove only our Copilot link")
    args = parser.parse_args()
    install(args.agent, args.unlink)
