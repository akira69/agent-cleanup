<p align="center">
  <img src="assets/hero.jpg" alt="agent-cleanup: reclaim the disk space AI coding agents leave behind" width="100%">
</p>

<h1 align="center">agent-cleanup</h1>

<p align="center">
  <b>Archive completed agent runs to a NAS and clean up stale git worktrees, merged branches, <code>node_modules</code>, package caches and logs. Review session history without deleting it.</b><br>
  Works as a <code>/cleanup</code> skill in Claude Code, Codex, Cursor, Gemini CLI, OpenCode and GitHub Copilot, or as a standalone Python CLI.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-3776AB.svg?logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20WSL%20%7C%20Windows-555.svg" alt="macOS, Linux, WSL and Windows">
  <a href="https://agentskills.io"><img src="https://img.shields.io/badge/Agent%20Skills-compatible-2ea44f.svg" alt="Agent Skills compatible"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#limit-a-scan-to-selected-clients">Select agents</a> ·
  <a href="#use">Use</a> ·
  <a href="#archive-generated-agent-runs">NAS archiving</a> ·
  <a href="#what-it-finds">What it finds</a> ·
  <a href="#safety">Safety</a> ·
  <a href="#faq">FAQ</a>
</p>

---

This fork of [luchasarie/agent-cleanup](https://github.com/luchasarie/agent-cleanup) supports macOS, Linux, WSL and native Windows (experimental). Run it from the command line or install the skill for one, several or all six supported clients.

- **Review one agent at a time.** Use `scan --agent copilot --all` to include protected VS Code worktrees. Repeat `--agent` to combine clients. Omit it for a general cleanup scan.
- **Free space after a merge.** Run `scan` to review worktrees, branches and caches, then `apply` to remove selected items.
- **Keep older runs on a NAS.** Run [`archive`](#archive-generated-agent-runs) to preview completed runs. With `--move`, it copies eligible runs to a mounted volume, verifies them and removes the local copies.

<p align="center">
  <img src="assets/demo.svg" alt="agent-cleanup scan output: merged worktrees, uv cache and stale node_modules marked REMOVE, a dirty worktree and Codex diagnostic logs marked NEEDS-DECISION, 21.4 GB reclaimable" width="820">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/flow-dark.svg">
    <img src="assets/flow-light.svg" alt="How it works: scan, classify into REMOVE, NEEDS-DECISION, KEEP-ACTIVE or SKIP, confirm once, then apply after re-checking each item" width="820">
  </picture>
</p>

## Install

Choose the setup for your operating system. **Windows is optional.** macOS and Linux run the tool directly with Python and Git.

| Platform | Setup | Command |
|---|---|---|
| macOS | Python 3.9+ and Git | `python3` |
| Linux | Python 3.9+ and Git | `python3` |
| WSL | Python 3.9+ and Git inside the Linux distribution | `python3` |
| [Native Windows](#native-windows-experimental) (experimental) | Tested with CPython 3.13 and Git for Windows | `python` |

The optional [GitHub CLI](https://cli.github.com) lets cleanup check pull request status. Without it, cleanup uses local Git history and content comparisons.

Clone the repository for the [standalone CLI](#without-an-agent) or the built-in skill installer.

```sh
git clone https://github.com/akira69/agent-cleanup
cd agent-cleanup
```

If you already use the [`skills` installer](https://github.com/vercel-labs/skills), you can install directly with `npx skills add akira69/agent-cleanup`.

### Choose a client

To install the skill, run **one** command from the trusted checkout. Substitute `python3` for `python` on macOS, Linux and WSL.

| Installation | Command | Destination |
|---|---|---|
| Copilot only | `python scripts/install_shared.py --agent copilot` | `~/.copilot/skills/cleanup` |
| Codex only | `python scripts/install_shared.py --agent codex` | `~/.codex/skills/cleanup` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `python scripts/install_shared.py --agent claude` | `~/.claude/skills/cleanup` |
| [Cursor](https://cursor.com/docs/context/skills) | `python scripts/install_shared.py --agent cursor` | `~/.cursor/skills/cleanup` |
| [Gemini CLI](https://geminicli.com/docs/cli/tutorials/skills-getting-started/) | `python scripts/install_shared.py --agent gemini` | `~/.gemini/skills/cleanup` |
| [OpenCode](https://opencode.ai/docs/skills/) | `python scripts/install_shared.py --agent opencode` | `~/.config/opencode/skills/cleanup` |
| Selected clients | `python scripts/install_shared.py --agent claude --agent codex` | Only the named destinations |
| All six clients | `python scripts/install_shared.py --agent all` | All six destinations, including missing ones |
| Other compatible clients | `python scripts/install_shared.py --agent agents` | `~/.agents/skills/cleanup` |

With no argument, the installer uses existing client homes among the six listed above. If none exists, choose a destination explicitly. It honors `CODEX_HOME`, `COPILOT_HOME`, [`CLAUDE_CONFIG_DIR`](https://code.claude.com/docs/en/env-vars) and `XDG_CONFIG_HOME` for OpenCode. Use absolute paths. Directory presence is only a hint. Select specific clients if old installations left folders behind.

Repeat `--agent` for any subset. The installer also accepts `--agent both` for Codex and Copilot. Some clients discover skills from other clients' folders too. This setting limits where the installer writes. If you already use `~/.agents/skills/cleanup`, use `--agent agents` to maintain that shared copy. The shared folder is separate from the six client destinations.

Run the same command after pulling updates. The installer checks local edits against `.cleanup-install.json` beside the skill. Identical files can be adopted. Extra files stay in place. Back up and reconcile customized files before retrying.

When Codex and Copilot are selected together, Windows gets two copies without requiring symlink permission. On macOS, Linux and WSL a fresh dual installation links Copilot to Codex. Previously managed independent copies stay separate. Updating the target of a shared link affects both clients. Use `python3 scripts/install_shared.py --unlink` to remove only the Copilot link. Open a fresh chat and check for `/cleanup`.

### Native Windows (experimental)

From PowerShell in the cloned repository, adjust the project folder and review the scan before previewing any removals.

```powershell
$scriptPath = ".\skills\cleanup\scripts\agent_cleanup.py"
python $scriptPath scan --root "$HOME\Code" --only git --all
$plan = Read-Host "Plan ID from the reviewed scan"
python $scriptPath apply --plan $plan --recommended --dry-run
```

Close editors and stop builds before applying. Exclusive access probes cannot detect unsaved buffers or prevent later writes. Missing worktrees, junctions and inaccessible targets are retained. Use semicolons between protection paths. The Windows Recycle Bin is outside the scan.

For `archive`, use a dedicated private folder on an existing mapped SMB drive or UNC share. Check its identity and inherited access permissions before using `--move`. Use only disposable generated files. Tar does not preserve Windows ACLs or alternate data streams. The optional Windows integration test uses `AGENT_CLEANUP_TEST_SHARE` to create and remove a unique fixture folder.

### Limit a scan to selected clients

Installation controls which clients can find the skill. **Scan scope is separate.** Without `--agent`, the CLI scans the usual categories and skips missing client folders. Repeat `--agent` to combine clients.

```sh
python3 skills/cleanup/scripts/agent_cleanup.py scan --agent claude --all --min-size 0
python3 skills/cleanup/scripts/agent_cleanup.py scan --agent codex --only git --all
python3 skills/cleanup/scripts/agent_cleanup.py scan --agent claude --agent copilot --only agents --min-size 0 --all
python3 skills/cleanup/scripts/agent_cleanup.py scan --agent all --all
```

Client scans include local Git worktrees, their artifacts and client storage where supported. Codex, Cursor, Conductor and Vibe Kanban use their configured worktree locations. Claude Code uses the repository's `.claude/worktrees` folder. Copilot worktrees require verified VS Code session metadata. Generic VS Code chat storage is included for review only. Gemini and OpenCode cover storage. Worktree location defines scope and does not prove who created a checkout.

`--agent all` selects all eight known scan sources, including the Conductor and Vibe Kanban worktree locations. The separate `--all` flag shows protected and skipped entries. Client scans exclude standalone branches, unknown worktrees, general archives, caches and trash. Omit `--fetch` and `--remote`. Manual pins and other clients' active sessions remain protected. For unverified Copilot CLI worktrees use an unfiltered `scan --repo PATH --only git --all` and review ownership manually.

### Worktrees and session history

[VS Code sessions](https://code.visualstudio.com/docs/agents/run/worktrees) can share a checkout or work in separate Git worktrees. [Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference) defaults to `<repo>.worktrees/` and supports custom locations. Use `scan --repo /path/to/repo --only git,artifacts --all` to include registered sibling worktrees. Use `--agent-root` for additional checkout roots. A branch name or folder suffix cannot establish who created it. Unverified entries in Copilot containers are skipped. Aliases and overlapping roots count once.

`scan --only agents --all --min-size 0` reports session storage as **SKIP**. It measures files without reading conversations. The scanner checks Code and Code - Insiders under `~/Library/Application Support` on macOS and `$XDG_CONFIG_HOME` (default `~/.config`) on Linux. It looks for `User/workspaceStorage/*/{chatSessions,chatEditingSessions}`, empty-window chats and `User/globalStorage/github.copilot-chat`. These are local implementation details and can vary. The extension directory includes other state, so its size is an upper bound for chat history. Set `AGENT_CLEANUP_VSCODE_USER` to an additional local User directory if needed.

The scanner checks local VS Code and Insiders profiles for `agentSessionData/*/session.db`. It reads selected ownership and archive fields from `session_metadata` in read-only mode. It labels a worktree **VS Code Copilot** when the session's checkout and repository agree with Git registration. Opening a folder in VS Code alone does not establish ownership.

| Platform | Default VS Code data folder |
|---|---|
| macOS | `~/Library/Application Support/Code` |
| Windows | `%APPDATA%\Code` |
| Linux | `$XDG_CONFIG_HOME/Code` or `~/.config/Code` |

Use `scan --only git --all` to see protected worktrees. Active or uncertain session links protect the checkout and its contents. An archived session still requires normal Git checks. Worktrees discovered only through session metadata outside the requested repositories are review-only. These local databases can be missing or inaccessible. Pin any uncertain checkout with `.keep`.

Recent chat files mapped by a local single-folder `workspace.json` protect the checkout during scan, apply and archive moves. If a session database or recent workspace mapping exists but cannot be read, close the writer, check access and rescan. Missing mappings, idle editors, remote sessions, multi-root workspaces and unsaved buffers may be invisible. Set `AGENT_CLEANUP_PROTECT` to absolute paths separated by semicolons on Windows or colons on macOS and Linux. Keep these settings local.

## Use

For generated runs, see [NAS archiving](#archive-generated-agent-runs). The steps below cover ordinary cleanup.

In your agent, type `/cleanup`, or ask something like *"my disk is full, clean up"* or *"delete merged worktrees"*. The agent:

1. Scans. By default it covers the current repo, the agent worktree folders, package caches, agent logs and the trash. For a whole-machine sweep it adds the folders where your projects live.
2. Asks once. REMOVE items are pre-selected. Each NEEDS-DECISION item is listed on its own with what is unique in it. KEEP-ACTIVE and SKIP items are never offered.
3. Applies what you picked. Each item is re-checked first, so anything that changed since the scan is skipped.
4. Reports the space freed and what it left behind, with the reason. For logs that keep growing, it points you at the agent's own retention setting.

### Without an agent

Run these commands from the cloned repository on macOS, Linux or WSL. For PowerShell, see [Native Windows](#native-windows-experimental). Each scan prints a plan ID (`plan_id` in JSON). Every apply requires that ID, including a dry run. Plans expire after 24 hours. Rescan after an upgrade or a change of operating system.

```sh
S=skills/cleanup/scripts/agent_cleanup.py
python3 "$S" scan --root "$HOME/code" --only git --all
PLAN=REVIEWED_PLAN_ID                    # replace with the ID from this scan
python3 "$S" apply --plan "$PLAN" --recommended --dry-run
```

To remove only the items you reviewed, replace `--recommended --dry-run` with their IDs, for example `apply --plan "$PLAN" 3 5`. To preview those same IDs first, add `--dry-run`. Deleting remote branches requires `--remote` on both the scan and the apply command.

| Option | Default | |
|---|---|---|
| `--root DIR` | none | Folder of projects to sweep (repeatable) |
| `--only` | all | Any of `git,artifacts,archives,caches,agents,trash` |
| `--stale-days` | 14 | Untouched this long counts as stale |
| `--keep-days` | 30 | Agent logs newer than this are kept |
| `--recent-hours` | 24 | Merged worktrees with any file outside disposable folders like `node_modules` edited this recently are KEEP-ACTIVE, since an agent may still be working in them |
| `--min-size` | 20M | Hide storage items smaller than this |
| `--fetch` | off | `git fetch --prune` each repo first, so merge checks see the latest base branch |
| `--remote` | off | Also offer deleting merged branches on `origin` |
| `--base` | per repo | Base branch (default: `origin/HEAD`, then `main`/`master`) |
| `--agent-root DIR` | | Another folder where an agent keeps worktrees (also `AGENT_CLEANUP_WORKTREE_ROOTS`) |
| `--agent NAME` | unrestricted | Repeat for codex, copilot, claude, cursor, conductor, vibe-kanban, gemini or opencode. Use `all` for all eight. |
| `--json` | | Print the plan as JSON |

## Archive generated agent runs

Give each development effort its own directory under an ignored output path. Point `--runs` at the **effort directory**. Each immediate subdirectory represents one run.

```text
outputs/agent-runs/review/
├── 2026-04-01-a/    # .archive-ready, builds/, logs/, traces/
├── 2026-04-09-b/    # .keep
└── 2026-04-10-c/    # .active
```

### Set up an agent

Add a rule like this to the project's agent instructions and specify the approved archive location. Installing the skill alone schedules no transfers.

> Write generated files to a unique run folder and create `.active` before writing. After all writers close, remove `.active` and create an empty `.archive-ready` file at the run root. Pin dependencies with `.keep`. At task wrap-up, preview completed runs for this effort. Move them only when the project authorizes archiving to the mounted destination.

Keep source, credentials and unique deliverables outside these folders. The command excludes runs with tracked files, nested repositories, app bundles, Photos libraries, hard-linked files or symlinks. It also protects sibling runs targeted by detected symlinks. Use `.keep` for dependencies outside the scan. Use a platform-specific backup tool for files requiring macOS extended attributes or ACLs.

### Preview and move

From your project directory, adjust the script and NAS paths for your installation. For a repository checkout, set `S` to the absolute path of `skills/cleanup/scripts/agent_cleanup.py`.

```sh
S="$HOME/.codex/skills/cleanup/scripts/agent_cleanup.py"
RUNS="outputs/agent-runs/review"
DEST="/Volumes/Data/review"
python3 "$S" archive --runs "$RUNS" --destination "$DEST"
```

Preview lists candidates. By default, `--keep 2` protects the two newest eligible runs even if both are old. Of the remainder, only runs whose newest modification is older than `--days 7` qualify. Marker files count toward that age. Seven days and two eligible runs are enforced minimums. Increase either for stricter retention.

Keep private paths and expected NAS identity in local configuration. Verify the actual mount source and any project identity marker before authorizing a move. The script checks mount and directory continuity but cannot authenticate a particular NAS. Confirm the intended share is mounted and the destination directory exists on a separate volume. Moving requires enough temporary space for one compressed run and, outside native Windows, `lsof`. **The following command processes every eligible run without another prompt.** It recomputes eligibility each time.

```sh
python3 "$S" archive --runs "$RUNS" --destination "$DEST" --days 7 --keep 2 --move
```

The move checks for open files and changes, creates a dated folder per run, reads back `run.tar.gz` and compares its SHA-256 with the local package. It records the original path, archive path and digest in `receipt.json`. Before local removal it rechecks the transferred package, source, protected paths, retention rules and receipt against the original digest. Keep writers stopped and the destination private throughout the move. These checks cannot lock out concurrent changes.

| Result | Meaning |
|---|---|
| `SKIP` | The run was busy or changed before packaging. |
| `VERIFIED` | The remote package and receipt passed verification. |
| `RETAINED` | The final checks prevented local removal. |
| `MOVED` | Local removal completed. |

If a transfer stops, inspect the last reported path. Treat folders without a verified receipt as incomplete. Retrying creates a fresh folder. If removal stopped partway through, check the verified package before restoring missing files.

### Restore a run

In the dated archive folder, check the original path in `receipt.json`. For a trusted archive, run this block to verify the checksum, list the contents and extract into a new directory. Review the restored files before copying them back.

```sh
(
  set -e
  expected=$(python3 -c 'import json; print(json.load(open("receipt.json"))["sha256"])')
  printf '%s  run.tar.gz\n' "$expected" | shasum -a 256 -c -
  tar -tzf run.tar.gz
  restore_dir=$(mktemp -d)
  tar -xzf run.tar.gz -C "$restore_dir"
  printf 'Restored to %s\n' "$restore_dir"
)
```

## What it finds

Each row shows the size of that item on its own. The total counts overlapping paths once. For example, if a 1 GB worktree contains 300 MB of recommended dependencies, removing the whole worktree adds about 700 MB to the recommended cleanup. The review heading shows that additional space. Actual disk savings can vary with shared storage and cache pruning.

| Kind | What | Class |
|---|---|---|
| `worktree` | Worktrees whose branch was merged (by PR, or because merging it changes nothing on the base branch, which catches squash and rebase merges) | REMOVE |
| `worktree` | Missing worktrees on an available drive on macOS, Linux or WSL. Cleanup removes the registration and evaluates the branch separately. Windows retains missing worktrees. | REMOVE / SKIP |
| `worktree` | Worktrees with uncommitted files, ignored files that aren't build output (`.env`, local data), unmerged commits, or a closed PR | NEEDS-DECISION |
| `branch` | Local branches with no worktree, classified the same way | REMOVE / NEEDS-DECISION |
| `remote-branch` | `origin` branches whose local copy is merged and whose remote tip is merged too (only with `--remote`) | REMOVE |
| `orphan-worktree` | Folders whose `.git` file points at a repository that no longer exists | NEEDS-DECISION |
| `artifacts` | `node_modules`, `.next`, `.nuxt`, `.turbo`, `target`, `.gradle`, `.pytest_cache`, `playwright-report`, … in projects with no file touched for `--stale-days` and no process running inside. Inside a git repo, only directories git ignores and tracks nothing in. | REMOVE |
| `build-output` | `dist`, `build`, `out`, `coverage`, `.venv`, `venv` in the same projects. They may hold a release, an export or hand-installed packages. | NEEDS-DECISION |
| `archive` / `backup` | `.zip`, `.tar.gz`, `.dump`, `.sql`, `.bak` files and `*.bak-*`, `*-backup(s)`, `*.old` folders untouched for `--stale-days` and not tracked by git | NEEDS-DECISION |
| `cache` | npm, pnpm, yarn, bun, pip, uv, Go build, Homebrew, Xcode DerivedData, Docker build cache. Cleared with the tool's own command where it has one. | REMOVE |
| `session-storage` | Chat history and session storage | SKIP |
| `agent-data` | Other agent logs and checkpoints older than `--keep-days` | NEEDS-DECISION |
| `trash` | The desktop trash | NEEDS-DECISION |

Left alone: open PRs, anything touched in the last `--stale-days`, branches created recently but not yet committed to, the main checkout and base branch, long-lived branches (`develop`, `staging`, `release/*`, …), branches that track a live remote branch, locked worktrees, worktrees mid-rebase, worktrees a running process is inside (so an agent mid-task keeps its checkout), and worktrees on a drive that isn't mounted.

### Agent folders it knows

| Agent | Worktrees | Logs and state | Built-in retention |
|---|---|---|---|
| Claude Code | `<repo>/.claude/worktrees/` (via `git worktree list`) | `~/.claude/projects`, `file-history`, `debug`, `shell-snapshots`, `paste-cache` | `cleanupPeriodDays` (default 30) |
| VS Code / Copilot | Git registration and local Copilot worktree metadata | VS Code User storage, agentSessionData and `$COPILOT_HOME` (default `~/.copilot`) session-state, session-store.db and logs | review only |
| Codex | `$CODEX_HOME/worktrees` | `$CODEX_HOME/sessions`, `archived_sessions`, `log` | none |
| Gemini CLI | | `~/.gemini/tmp` | `general.sessionRetention` (default 30d) |
| OpenCode | | `~/.local/share/opencode/snapshot`, `log` | none; `"snapshot": false` turns snapshots off |
| Cursor | `~/.cursor/worktrees`¹ | | `cursor.worktreeMaxCount` |
| Conductor | `~/conductor/workspaces`¹ | | |
| Vibe Kanban | `/var/tmp/vibe-kanban/worktrees` on Linux when both directories pass the ownership checks below | | cleans orphans on startup |

¹ Not stated in the tool's docs; a missing folder is skipped. If your agent keeps worktrees somewhere else, pass `--agent-root` or [open an issue](https://github.com/akira69/agent-cleanup/issues).

Worktrees in any other folder are found through their repository. A scan with `--root` covers every repo under it, and every repo lists all of its worktrees, wherever they live.

## Safety

These rules cover `scan` and `apply`. The [archive workflow](#archive-generated-agent-runs) records a separate receipt for each transfer.

Run cleanup from a trusted environment. It searches absolute directories on `PATH` for known tools and passes their absolute paths to subprocesses. Empty, relative and working-directory entries are excluded. This applies to Git and archive checks as well as cache commands. Keep the remaining directories and repositories trusted. If Git or `lsof` cannot be found, fix `PATH` before retrying.

The built-in Vibe Kanban location is a shared Linux path. Cleanup only discovers it automatically if `vibe-kanban` and `worktrees` are real directories owned by the current user and neither permits group or public writes. It checks them again before applying a plan to paths there.

- **`scan` doesn't change your files.** It runs git with optional locks off, so it doesn't refresh the index. The merge check may leave a few loose objects that `git gc` removes later. `--fetch` updates remote-tracking refs.
- **Deletion takes a pick.** `apply --recommended` takes REMOVE items only. NEEDS-DECISION items need their id. KEEP-ACTIVE and SKIP items are refused even by id. Remote branches need `--remote` on both scan and apply.
- **Re-checked before acting.** Each selected item gets a fresh check before execution. The scanner hashes changed Git files, unique ignored content, release outputs, old archives, backups, selected logs and trash contents. A large trash folder can take time to read. Use `--only` to narrow the scan. Incomplete inventories cannot authorize removal. Artifact sizes are estimates based on file lengths. Regenerable directories receive age and ownership checks.
- **git does the removal.** `git worktree remove` without `--force`, so git itself refuses a worktree that has changes. `--force` exists for when you've decided to throw those changes away.
- **Nothing unmerged is orphaned.** A branch with unmerged work is kept when its worktree goes. A detached worktree's commits, and a deleted branch's commits that no remote has, are saved under `refs/agent-cleanup/` first. A remote branch is deleted with a lease, so the push fails if anyone pushed to it after the scan.
- **Unknown means hands off.** If running processes can't be listed, every worktree counts as in use. If `git status` fails, the worktree is skipped.
- **Logged.** Each cleanup action is appended to `~/.local/state/agent-cleanup/history.jsonl`.

Use `apply --plan PLAN_ID --dry-run` with the same flags and IDs to preview cleanup commands. A preview cannot guarantee that a later operation will succeed.

## FAQ

### How do I delete git worktrees after their branch is merged?

Run `/cleanup` in your agent, or run the script by hand with `python3 ~/.claude/skills/cleanup/scripts/agent_cleanup.py scan --only git` (adjust the path to wherever you installed the skill; see [Without an agent](#without-an-agent)). A worktree counts as merged when its PR was merged on GitHub or when merging its branch would change nothing on the base branch, so squash and rebase merges are caught too. `apply` then runs `git worktree remove` for the ids you pick and keeps any branch that still has unmerged work.

### How do I free up disk space used by Claude Code?

Claude Code keeps task worktrees in `<repo>/.claude/worktrees/` and logs in `~/.claude/projects`, `file-history`, `debug`, `shell-snapshots` and `paste-cache`. `agent-cleanup` offers merged worktrees for removal and logs older than `--keep-days` (30 by default) for a decision. Project transcripts and memory are review-only. To stop logs piling up again, lower `cleanupPeriodDays` in Claude Code's settings.

### Where do Codex, Cursor and other agents keep their worktrees?

See [Agent folders it knows](#agent-folders-it-knows). Codex uses `$CODEX_HOME/worktrees` and keeps sessions under `$CODEX_HOME/sessions` with no built-in retention, so they grow until something deletes them. Cursor appears to use `~/.cursor/worktrees`, though its docs don't say so; the folder is skipped if it doesn't exist. Worktrees anywhere else are still found through their repository.

### Will it delete `node_modules` in a project I'm working on?

No. Build artifacts are only offered in projects where no file was touched for `--stale-days` (14 by default) and no process is running inside. In a git repo, only folders git ignores and tracks nothing in qualify. They come back with the next install or build.

### Is it safe to run?

`scan` doesn't change your files; with `--fetch` it updates remote-tracking refs. `apply` acts on the ids you pick, re-checks each one first, and skips anything that changed since the scan. Worktrees are removed by git without `--force`, unmerged commits are kept, and every action is logged. See [Safety](#safety).

### Can I use it without an AI agent?

Yes. Keep `agent_cleanup.py` and `run_archive.py` together in the scripts directory. The CLI uses Python 3.9+ and Git. Archive moves also require `lsof` outside native Windows. See [Without an agent](#without-an-agent).

### Does it delete branches on GitHub?

Only when you pass `--remote` to both `scan` and `apply`, and only branches whose local copy and remote tip are both merged. The push uses a lease, so it fails if anyone pushed to the branch after the scan.

## Development

Run the checks locally from the repository root. Use `python` on Windows. Ruff is a development dependency only.

```sh
ruff check --config skills/ruff.toml skills scripts
python3 -m unittest discover -s tests -v
```

To inspect the two line-specific security exceptions, add `--ignore-noqa --select S` to the Ruff command. They cover the checked Vibe Kanban path and the validated subprocess call.

Tests create disposable Git repositories and VS Code metadata databases. Platform-specific tests skip where unavailable. The [optional workflow](.github/workflows/test.yml) defines Ubuntu, macOS and Windows jobs. Its macOS jobs also mount a temporary disk image to exercise archive moves. Runs containing Mac resource forks are retained. Use a metadata-preserving backup for other extended attributes or ACLs.

PRs that add an agent's worktree or log location are welcome. Please include a link to where the agent documents it.

## License

[MIT](LICENSE)
