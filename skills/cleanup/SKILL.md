---
name: cleanup
description: Organize generated development runs, archive completed runs to a NAS, reclaim disk space and prune branches left behind by AI coding agents - merged or abandoned git worktrees, merged branches, stale build artifacts (node_modules, .venv, target), old archives and backups, package caches, and agent logs and review-only session history. Use when the user runs /cleanup, says the disk is full, or asks to clean up worktrees, branches, or storage.
license: MIT
metadata:
  version: "2.1.1"
  repository: https://github.com/akira69/agent-cleanup
---

# Cleanup

Python 3.9+ and git on macOS, Linux or WSL. gh (GitHub CLI) is optional and lets squash-merged branches be recognised by PR state.

Use trusted repositories and absolute tool directories on PATH. Cleanup excludes relative and working-directory entries. The built-in Linux Vibe Kanban location requires user-owned directories without group or public write permission.

Native Windows (experimental) uses CPython 3.13 and Git for Windows. Use `python`, semicolon-separated protection paths and a private mapped SMB or UNC folder. Confirm share identity and inherited permissions. Windows probes exclusive file and directory access at apply and move time instead of using lsof. Close editors and stop writers first. Keep files that require Windows metadata, ACLs or alternate streams.

Free disk space and prune branches with one scan, one confirmation, and one apply. Every deletion goes through `scripts/agent_cleanup.py` in this skill's directory. Right before acting, it re-checks each git item, artifact folder, archive and the trash, and skips anything that changed since the scan.

## Independent and shared clients

The CLI works independently. For installation or updates from a trusted checkout use `python3 scripts/install_shared.py --agent NAME`. Repeat `--agent` for any combination of `codex`, `copilot`, `claude`, `gemini`, `cursor` and `opencode`. Use `--agent all` only when the user wants all six destinations created. With no argument it selects existing client homes. Use `--agent agents` for the shared ~/.agents folder. Preserve customizations. Verify `/cleanup` in a fresh chat.

Codex and Copilot share files. Keep each scan's plan ID with its numbered items. Use Git registration to find worktrees, including sibling `<repo>.worktrees` folders. Never infer ownership from a name. Check both agents for active work. Recent local single-folder VS Code chat activity can be detected, but remote, idle, multi-root and unsaved work can be missed. Use `.keep` or local `AGENT_CLEANUP_PROTECT` paths for uncertain cases. Skip anything of uncertain ownership. Session history is review-only. Use `scan --only agents --all --min-size 0` to inspect sizes. For preview-only requests omit `--fetch`, use a temporary XDG_STATE_HOME and stop after the scan. If session metadata is unreadable, resolve the error before rescanning.

On macOS, Windows and Linux, use `scan --only git --all` to review VS Code Copilot ownership. The scanner checks local `agentSessionData` metadata against Git registration. Keep active and uncertain sessions protected. An archived session alone never authorizes deletion. Rescan after upgrading or switching platforms.

## Generated builds, logs and traces

Use this workflow separately from the general cleanup scan. Observe project-specific storage and retention instructions first.

1. When an agent chooses a location for large generated outputs, group them by effort and run under an ignored directory such as `outputs/agent-runs/<effort>/<UTC-timestamp>-<unique-id>/`. Keep logs, traces and generated builds together. Keep credentials, source, editable assets, user documents and irreplaceable deliverables outside. Use `.active` during writes. Close writers, remove `.active`, then create an empty `.archive-ready` file when the run is disposable after archiving. A `.keep` file pins it. Never mark mixed legacy directories based on age.
2. For each effort, preview with `python3 scripts/agent_cleanup.py archive --runs RUNS --destination DEST` using this skill's script path. Check the expected NAS identity and project folder. Inspect links from outside RUNS and pin any dependencies. Always keep at least the two newest eligible runs and seven days. Keep destination paths and NAS identity local. Verify the actual mount source and project identity marker before moving. Defer if uncertain. For Hellcats follow the local hellcats-archive skill at setup and wrap-up, including its separate Mac app procedure and limited authorization.
3. Append `--move` only for an authorized archive. Use an existing dedicated folder on a separate mounted volume. The command checks for open files, verifies SHA-256 on readback and rechecks the source. Report retained items, incomplete transfers, receipt locations and measured space recovered. For macOS app bundles or files requiring resource forks, follow the project's metadata-preserving archive procedure.
4. To restore, compare the package SHA-256 with receipt.json, inspect the tar listing and extract into an empty folder. Check before replacing any newer file.

## 1. Scope

Choose what to scan:

- **Specific clients** Use `scan --agent claude` for one client, repeat the flag for a subset (`--agent codex --agent copilot`), or use `--agent all` for every known client. In addition to the six installation targets, scans support `conductor` and `vibe-kanban` worktree locations. Limit results to matching storage and registered worktrees with their artifacts where supported. Use only local `git,artifacts,agents` categories. Omit `--fetch` and `--remote`. Check all clients for protections. Keep unverified worktrees out of client-specific cleanup.

- **This repo** (default): run from inside it with no `--root`. The scan covers this repo, the agent worktree folders (Codex, Copilot via registered Git worktrees, Cursor, Conductor, Vibe Kanban), package caches, agent logs and the trash.
- **Whole machine**: the user says disk full, all projects, or everything. Add `--root <dir>` for each folder that holds their projects. Look for the usual ones (`~/code`, `~/dev`, `~/src`, `~/projects`, `~/repos`, `~/Developer`, `~/Documents/*`). If none of them exist, ask the user.

Narrow with `--only git,artifacts,archives,caches,agents,trash` when the user asks for one kind, e.g. "just branches" → `--only git`. Add `--remote` only when the user wants merged branches deleted on `origin` too.

Done when the scan command is chosen.

## 2. Scan

```
python3 <skill-dir>/scripts/agent_cleanup.py scan --fetch [--root DIR ...] [--only ...] [--remote]
```

The scan is read-only, apart from `--fetch` updating remote-tracking refs. It prints numbered items in four classes and saves the plan:

- `REMOVE`: merged into the base branch, regenerable, or a worktree whose directory is already gone (unregistering it keeps its branch).
- `NEEDS-DECISION`: holds something unique (uncommitted or ignored files, unmerged or unpushed commits, build output, archives, old logs).
- `KEEP-ACTIVE` and `SKIP`: open PRs, recent work (including merged worktrees with files edited in the last `--recent-hours`), long-lived branches, the main checkout, locked or rebasing worktrees, anything a running process is inside, unmounted drives. Never act on these.

`--help` lists the thresholds (`--stale-days`, `--keep-days`, `--min-size`).

Done when the plan is printed with its reclaimable total.

## 3. One confirmation

Ask once, using your multi-select question tool if you have one, otherwise a single message, then wait for the answer:

- **REMOVE**, pre-selected, one line per item: id, size, path and note. When there are many, group lines by kind (worktrees, branches, artifacts, caches) and keep each id visible. Say that caches re-download on demand and artifacts come back on the next install or build.
- **Each NEEDS-DECISION item** on its own line, unselected: path, size, and what is unique in it (the note). Agent logs and archives cannot be recovered once deleted.
- **Remote branches**, if `--remote` was used, as a separate question: deleting them affects everyone using the repo.

KEEP-ACTIVE and SKIP get one summary line so the user knows they were seen.

Done when the user has answered.

## 4. Apply

Use the plan ID from the reviewed scan (`plan_id` in JSON) and exactly the item IDs the user picked. A changed or expired plan requires a new scan and confirmation.

```
python3 <skill-dir>/scripts/agent_cleanup.py apply --plan PLAN_ID 1 2 5 9-14
```

Add `--remote` only when the picked ids include remote branches the user approved in their own question. `apply --recommended` takes every REMOVE item; use it only when the user approved all of them and nothing else.

`apply` prints one line per item: done, skipped (changed since the scan, gone, or now in use), refused, or failed with git's reason. Report each one as printed. Leave skipped and refused items in place; the next scan classifies them again. If the plan is more than 24 hours old, `apply` refuses it: scan again and confirm again.

`git worktree remove` refuses a worktree with uncommitted changes. Add `--force` only for ids where the user explicitly accepted losing those changes. A detached worktree's unique commits, and any deleted branch's commits that no remote has, are saved under `refs/agent-cleanup/` before removal.

Done when every picked id has a result line.

## 5. Report

Tell the user:

- how much space was freed;
- what was removed;
- what was left and why;
- for each `agent-data` item, the agent's built-in retention setting named in its note, so the logs stop piling up.

Every action is logged to `~/.local/state/agent-cleanup/history.jsonl`.
