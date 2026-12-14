"""End-to-end tests: build real git fixtures, run scan and apply as a user would.

Run: python3 -m unittest discover -s tests -v
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "cleanup" / "scripts" / "agent_cleanup.py"
OLD = time.time() - 60 * 86400


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agent-cleanup-test-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        APPDATA=str(self.home / "AppData/Roaming"), XDG_STATE_HOME=str(self.tmp / "state"),
                        AGENT_CLEANUP_NO_GH="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        for key in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "AGENT_CLEANUP_WORKTREE_ROOTS",
                    "AGENT_CLEANUP_VSCODE_USER", "AGENT_CLEANUP_PROTECT"):
            self.env.pop(key, None)
        self.dev = self.tmp / "dev"
        self.dev.mkdir()
        self.origin = self.tmp / "origin.git"
        self.sh("git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.repo = self.dev / "app"
        self.sh("git", "clone", "-q", str(self.origin), str(self.repo))
        self.commit(self.repo, "README.md", "hello\n")
        self.git("push", "-q", "-u", "origin", "main")

    def sh(self, *args, cwd=None, env=None):
        return subprocess.run(args, cwd=cwd, env=env or self.env, check=True,
                              capture_output=True, text=True).stdout

    def git(self, *args, cwd=None, env=None):
        return self.sh("git", "-C", str(cwd or self.repo), *args, env=env)

    def commit(self, where, name, text, old=False):
        (Path(where) / name).write_text(text)
        env = dict(self.env)
        if old:
            stamp = f"@{int(OLD)} +0000"
            env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        self.git("add", name, cwd=where)
        self.git("commit", "-q", "-m", f"add {name}", cwd=where, env=env)

    def cli(self, *args, check=True):
        if args[0] == "apply" and "--plan" not in args:
            args = (*args, "--plan", self.plan_id)
        p = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.tmp, env=self.env,
                           capture_output=True, text=True, check=False)
        if args[0] == "scan" and "--json" in args and not p.returncode:
            self.plan_id = json.loads(p.stdout)["plan_id"]
        if check and p.returncode not in (0, 1):
            self.fail(f"exit {p.returncode}\n{p.stdout}\n{p.stderr}")
        return p

    def call(self, expr, *args):
        """Evaluate expr with the script imported as `a` (sys.argv[1:] = args); returns its JSON."""
        code = ("import json, sys; sys.path.insert(0, sys.argv.pop(1)); import agent_cleanup as a\n"
                f"print(json.dumps({expr}))")
        return json.loads(self.sh(sys.executable, "-c", code, str(SCRIPT.parent), *args, cwd=self.tmp))

    def scan(self, *extra):
        out = self.cli("scan", "--json", "--min-size", "0", "--only", "git,artifacts,archives",
                       "--root", str(self.dev), *extra).stdout
        return json.loads(out)["items"]

    def find(self, items, kind, needle):
        hits = [i for i in items if i["kind"] == kind
                and (needle in i["path"] or needle == i.get("branch"))]
        self.assertEqual(len(hits), 1, f"{kind} {needle}: {hits}")
        return hits[0]

    def worktree(self, name, branch):
        path = self.dev / name
        self.git("worktree", "add", "-q", "-b", branch, str(path))
        return path

    def age(self, path):
        """Make a checkout look untouched for 60 days."""
        idx = self.git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=path).strip()
        for p in [Path(idx), *Path(path).rglob("*"), Path(path)]:
            if not p.is_symlink() and (p == Path(idx) or ".git" not in p.parts or p.name == ".git"):
                os.utime(p, (OLD, OLD))


class ScanTests(Fixture):
    def test_copilot_worktree_alias_and_recent_chat_block_apply(self):
        container = self.dev / "app.worktrees"
        container.mkdir()
        wt = self.worktree("app.worktrees/task one", "feature")
        self.commit(wt, "file", "new")
        self.git("merge", "--ff-only", "feature")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        alias = container
        if os.name != "nt":  # Windows explicitly refuses aliased roots.
            alias = self.home / ".codex/worktrees"
            alias.parent.mkdir()
            alias.symlink_to(container)
        row = self.find(self.scan("--agent-root", str(container), "--root", str(alias)), "worktree", str(wt))
        self.assertEqual(row["class"], "REMOVE")
        workspace = self.tmp / "Code/User/workspaceStorage/id"
        self.env["AGENT_CLEANUP_VSCODE_USER"] = str(self.tmp / "Code/User")
        (workspace / "chatSessions").mkdir(parents=True)
        (workspace / "workspace.json").write_text(json.dumps({"folder": wt.as_uri()}))
        result = self.cli("apply", str(row["id"]), "--force")
        self.assertIn("skipped", result.stdout)
        self.assertTrue(wt.exists())
        self.assertEqual(self.find(self.scan(), "worktree", str(wt))["class"], "SKIP")

    def test_run_and_pin_protect_enclosing_deletions(self):
        outer = self.dev / "project-backup"
        run = outer / "outputs/agent-runs/test/one"
        (run / "node_modules").mkdir(parents=True)
        (run / ".archive-ready").touch()
        (run / "bundle.zip").touch()
        for path in [*outer.rglob("*"), outer]:
            os.utime(path, (OLD, OLD))
        rows = self.scan("--root", str(run))
        self.assertFalse([i for i in rows if str(outer) in i["path"] and i["class"] != "SKIP"])
        self.assertTrue(run.exists())

    def test_other_agent_pin_after_scan_and_unknown_worktree(self):
        project = self.dev / "plain"
        modules = project / "node_modules"
        modules.mkdir(parents=True)
        unknown = self.dev / "app.worktrees/unknown/node_modules"
        unknown.mkdir(parents=True)
        for path in (modules, project, unknown, unknown.parent, unknown.parent.parent):
            os.utime(path, (OLD, OLD))
        rows = self.scan()
        self.assertFalse([i for i in rows if "unknown" in str(i)])
        row = self.find(rows, "artifacts", str(project))
        self.env["AGENT_CLEANUP_PROTECT"] = str(project)
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        del self.env["AGENT_CLEANUP_PROTECT"]
        (modules / ".active").touch()
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        self.assertTrue(modules.exists())

    def test_agent_filter_with_absent_and_mixed_clients(self):
        self.assertEqual(self.scan("--only", "agents", "--agent", "copilot"), [])
        self.assertFalse(any(self.home.iterdir()))
        stores = {"codex": ".codex/sessions", "copilot": ".copilot/session-state",
                  "claude": ".claude/projects", "gemini": ".gemini/tmp"}
        for folder in stores.values():
            (self.home / folder).mkdir(parents=True)
        for agent, folder in stores.items():
            rows = self.scan("--only", "agents", "--agent", agent)
            self.assertEqual([(i["path"], i["class"]) for i in rows], [(str(self.home / folder), "SKIP")])
        rows = self.scan("--only", "agents")
        self.assertEqual(len(rows), len(stores))
        rows = self.scan("--only", "agents", "--agent", "all")
        self.assertEqual({i["path"] for i in rows}, {str(self.home / folder) for folder in stores.values()})
        rows = self.scan("--only", "agents", "--agent", "claude", "--agent", "gemini")
        self.assertEqual({i["path"] for i in rows}, {str(self.home / stores[a]) for a in ("claude", "gemini")})
        for flags in (("--only", "caches"), ("--remote",), ("--agent", "typo")):
            self.assertEqual(self.cli("scan", "--agent", "codex", *flags, check=False).returncode, 2)

    def test_claude_storage_and_registered_worktrees(self):
        profile = self.home / "claude-profile"
        self.env["CLAUDE_CONFIG_DIR"] = str(profile)
        (profile / "projects").mkdir(parents=True)
        wt = self.repo / ".claude/worktrees/task"
        wt.parent.mkdir(parents=True)
        self.git("worktree", "add", "-q", "-b", "claude-task", str(wt))
        self.worktree("claude-looking", "claude-looking")
        rows = self.scan("--only", "git,agents", "--agent", "claude")
        self.assertEqual({i["path"] for i in rows}, {str(wt), str(profile / "projects")})
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".copilot").exists())

    def test_client_selection_limits_log_actions(self):
        logs = [self.home / name for name in (".codex/log/old", ".claude/debug/old")]
        for log in logs:
            log.parent.mkdir(parents=True)
            log.write_text("old log")
            os.utime(log, (OLD, OLD))
        row, = self.scan("--only", "agents", "--agent", "codex")
        self.assertEqual(row["agent"], "Codex")
        self.assertEqual(self.cli("apply", str(row["id"])).returncode, 0)
        self.assertFalse(logs[0].exists())
        self.assertTrue(logs[1].exists())

    def test_session_history_is_review_only(self):
        paths = [self.home / ".copilot/session-state", self.home / ".codex/sessions",
                 self.home / ".codex/archived_sessions", self.tmp / "Code/User/workspaceStorage/x/chatSessions",
                 self.tmp / "Code/User/globalStorage/github.copilot-chat"]
        self.env["AGENT_CLEANUP_VSCODE_USER"] = str(self.tmp / "Code/User")
        for path in paths:
            path.mkdir(parents=True)
            (path / "old.jsonl").write_text("private")
            os.utime(path / "old.jsonl", (OLD, OLD))
        rows = self.scan("--only", "agents")
        self.assertEqual({r["path"] for r in rows}, set(map(str, paths)))
        self.assertTrue(all(r["class"] == "SKIP" for r in rows))
        self.assertNotIn("private", json.dumps([r["note"] for r in rows]))
        self.assertEqual(self.cli("apply", *[str(i["id"]) for i in rows]).returncode, 1)
        self.assertTrue(all((p / "old.jsonl").exists() for p in paths))

    def test_locked_checkout_and_new_output_block_artifacts(self):
        self.commit(self.repo, ".gitignore", "node_modules/\n", old=True)
        wt = self.worktree("task", "task")
        modules = wt / "node_modules"
        modules.mkdir()
        self.age(wt)
        row = self.find(self.scan("--only", "artifacts"), "artifacts", str(wt))
        self.git("worktree", "lock", str(wt))
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        self.git("worktree", "unlock", str(wt))
        (modules / "fresh").touch()
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        self.assertTrue(modules.exists())

    def test_replaced_worktree_has_unknown_owner(self):
        wt = self.worktree("task", "task")
        (wt / ".git").unlink()
        self.assertEqual(self.find(self.scan(), "worktree", str(wt))["class"], "SKIP")

    def test_grouped_artifacts_and_parent_count_once(self):
        rows = [
            {"kind": "artifacts", "path": "/app", "size": 700, "paths": ["/app/lib/modules", "/app/cache"],
                 "path_sizes": {"/app/lib/modules": 500, "/app/cache": 200}},
            {"kind": "worktree", "path": "/app/lib", "size": 800},
            {"kind": "archive", "path": "/app/library", "size": 30},
            {"kind": "cache", "path": "", "size": 10},
        ]
        for i, row in enumerate(rows):
            row.update({"id": i, "note": "", "class": "REMOVE" if i == 0 else "NEEDS-DECISION"})
        self.assertEqual(self.call(f"a.unique_bytes({rows!r})"), 1040)
        output = self.call(f"a.render({rows!r}, False)")
        self.assertIn("340 B additional", output)
        self.assertIn("700 B recommended", output)
        self.assertIn("up to 1 KB", output)


    def test_squash_merged_worktree_is_remove(self):
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "--squash", "feat")
        self.git("commit", "-q", "-m", "squash feat")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        it = self.find(self.scan(), "worktree", "app-feat")
        self.assertEqual(it["class"], "REMOVE")
        self.assertIn("content already on origin/main", it["note"])
        self.assertIn("1 local-only commit(s) saved", it["note"])

    def test_merged_worktree_edited_recently_is_kept(self):
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat")
        self.git("push", "-q", "origin", "main")
        it = self.find(self.scan(), "worktree", "app-feat")
        self.assertEqual(it["class"], "KEEP-ACTIVE")
        self.assertIn("files touched 0h ago", it["note"])
        self.assertEqual(self.find(self.scan("--recent-hours", "0"), "worktree", "app-feat")["class"], "REMOVE")

    def test_fresh_disposable_output_does_not_count_as_recent_work(self):
        (self.repo / ".gitignore").write_text("node_modules/\n*.log\nnext-env.d.ts\n.husky/_/\n")
        (self.repo / ".husky").mkdir()
        (self.repo / ".husky" / "pre-commit").write_text("npm test\n")
        self.git("add", ".gitignore", ".husky/pre-commit")
        self.git("commit", "-q", "-m", "ignores")
        self.git("push", "-q", "origin", "main")
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        (wt / "node_modules" / "pkg").mkdir(parents=True)   # bumps the worktree folder's mtime too
        (wt / "node_modules" / "pkg" / "index.js").write_text("x")
        (wt / "build.log").write_text("x")
        (wt / "next-env.d.ts").write_text("x")
        (wt / ".husky" / "_").mkdir()
        (wt / ".husky" / "_" / "h").write_text("x")
        self.assertEqual(self.find(self.scan(), "worktree", "app-feat")["class"], "REMOVE")
        (wt / "feat.txt").write_text("edited again\n")
        self.git("commit", "-q", "-am", "more", cwd=wt)
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat again")
        self.git("push", "-q", "origin", "main")
        self.assertEqual(self.find(self.scan(), "worktree", "app-feat")["class"], "KEEP-ACTIVE")

    def test_husky_hook_shims_are_disposable(self):
        (self.repo / ".gitignore").write_text(".husky/_/\n")
        (self.repo / ".husky").mkdir()
        (self.repo / ".husky" / "pre-commit").write_text("npm test\n")
        self.git("add", ".gitignore", ".husky/pre-commit")
        self.git("commit", "-q", "-m", "husky")
        self.git("push", "-q", "origin", "main")
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat")
        self.git("push", "-q", "origin", "main")
        (wt / ".husky" / "_").mkdir()
        (wt / ".husky" / "_" / "pre-commit").write_text("#!/bin/sh\n")
        self.age(wt)
        self.assertEqual(self.find(self.scan(), "worktree", "app-feat")["class"], "REMOVE")

    def test_entries_inside_husky_shims_are_disposable(self):
        names = [".husky/_", ".husky/_/husky.sh", "web/.husky/_/pre-commit", ".husky/pre-commit", "x.husky/_/h"]
        self.assertEqual(self.call(f"[a.disposable(n) for n in {names!r}]"), [True, True, True, False, False])

    def test_merged_worktree_too_big_to_walk_needs_decision(self):
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        self.env["AGENT_CLEANUP_TREE_LIMIT"] = "1"
        it = self.find(self.scan(), "worktree", "app-feat")
        self.assertEqual(it["class"], "NEEDS-DECISION")
        self.assertIn("merged into origin/main, but too many files to confirm", it["note"])

    @unittest.skipIf(os.name == "nt", "fixture uses a POSIX shell gh stub")
    def test_pr_merged_branch_notes_local_only_commits(self):
        self.git("branch", "pr-branch")
        self.git("switch", "-q", "pr-branch")
        self.commit(self.repo, "p.txt", "only local\n", old=True)
        tip = self.git("rev-parse", "HEAD").strip()
        self.git("switch", "-q", "main")
        fake = self.tmp / "bin"
        fake.mkdir()
        pr = [{"headRefName": "pr-branch", "state": "MERGED", "number": 7, "headRefOid": tip,
               "baseRefName": "main"}]
        (fake / "gh").write_text(f"#!/bin/sh\necho '{json.dumps(pr)}'\n")
        (fake / "gh").chmod(0o755)
        self.env.pop("AGENT_CLEANUP_NO_GH")
        self.env["PATH"] = f"{fake}{os.pathsep}{self.env['PATH']}"
        it = self.find(self.scan(), "branch", "pr-branch")
        self.assertEqual(it["class"], "REMOVE")
        self.assertEqual(it["note"], "PR #7 merged; 1 local-only commit(s) saved under refs/agent-cleanup/ on delete")

    def test_dirty_worktree_needs_decision(self):
        wt = self.worktree("app-dirty", "dirty")
        (wt / "scratch.txt").write_text("wip\n")
        it = self.find(self.scan(), "worktree", "app-dirty")
        self.assertEqual(it["class"], "NEEDS-DECISION")
        self.assertIn("uncommitted", it["note"])

    def test_missing_worktree_checks_drive_availability(self):
        wt = self.worktree("app-gone", "gone")
        shutil.rmtree(wt)
        it = self.find(self.scan(), "worktree", "app-gone")
        self.assertEqual(it["class"], "SKIP" if os.name == "nt" else "REMOVE")

    def test_fresh_branch_kept_and_stale_unmerged_needs_decision(self):
        self.git("branch", "fresh")
        self.git("switch", "-q", "-c", "old")
        self.commit(self.repo, "old.txt", "old\n", old=True)
        self.git("switch", "-q", "main")
        items = self.scan()
        self.assertEqual(self.find(items, "branch", "fresh")["class"], "KEEP-ACTIVE")
        old = self.find(items, "branch", "old")
        self.assertEqual(old["class"], "NEEDS-DECISION")
        self.assertIn("stale", old["note"])

    def test_main_checkout_skipped(self):
        it = self.find(self.scan(), "worktree", str(self.repo))
        self.assertEqual(it["class"], "SKIP")

    def test_orphan_worktree(self):
        orphan = self.dev / "orphan"
        orphan.mkdir()
        (orphan / ".git").write_text(f"gitdir: {self.tmp}/deleted/.git/worktrees/orphan\n")
        rows = self.scan()
        if os.name == "nt":
            self.assertFalse(any(i["kind"] == "orphan-worktree" for i in rows))
        else:
            self.assertEqual(self.find(rows, "orphan-worktree", "orphan")["class"], "NEEDS-DECISION")

    def test_artifacts_in_stale_project_only_when_ignored(self):
        (self.repo / ".gitignore").write_text("node_modules/\n")
        self.commit(self.repo, ".gitignore", "node_modules/\n", old=True)
        (self.repo / "node_modules" / "x").mkdir(parents=True)
        (self.repo / "node_modules" / "x" / "i.js").write_text("1")
        (self.repo / "dist").mkdir()  # not ignored: must not be offered
        self.git("push", "-q", "origin", "main")
        self.age(self.repo)
        it = self.find(self.scan(), "artifacts", str(self.repo))
        self.assertEqual([Path(p).name for p in it["paths"]], ["node_modules"])

    def test_old_archive_and_backup_dir(self):
        (self.dev / "dump.tar.gz").write_bytes(b"x" * 10)
        backup = self.dev / "app.bak-20260101"
        backup.mkdir()
        (backup / "f").write_text("x")
        for p in (self.dev / "dump.tar.gz", backup / "f", backup):
            os.utime(p, (OLD, OLD))
        items = self.scan()
        self.assertEqual(self.find(items, "archive", "dump.tar.gz")["class"], "NEEDS-DECISION")
        self.assertEqual(self.find(items, "backup", "app.bak-20260101")["class"], "NEEDS-DECISION")


    def test_ignored_unique_file_blocks_remove(self):
        (self.repo / ".gitignore").write_text(".env\nnode_modules/\n")
        self.commit(self.repo, ".gitignore", ".env\nnode_modules/\n")
        self.git("push", "-q", "origin", "main")
        wt = self.worktree("app-env", "env")
        self.commit(wt, "f.txt", "x\n")
        self.git("merge", "-q", "--no-ff", "env", "-m", "merge env")
        self.git("push", "-q", "origin", "main")
        (wt / "node_modules").mkdir()
        self.age(wt)
        it = self.find(self.scan(), "worktree", "app-env")
        self.assertEqual(it["class"], "REMOVE")  # node_modules alone is disposable
        (wt / ".env").write_text("SECRET=1\n")
        it = self.find(self.scan(), "worktree", "app-env")
        self.assertEqual(it["class"], "NEEDS-DECISION")
        self.assertIn(".env", it["note"])

    def test_long_lived_branch_skipped(self):
        self.git("branch", "develop")
        self.assertEqual(self.find(self.scan(), "branch", "develop")["class"], "SKIP")

    def test_new_branch_at_old_base_is_kept(self):
        self.git("switch", "-q", "-c", "base-old")  # make main's tip old
        self.git("switch", "-q", "main")
        env = dict(self.env, GIT_COMMITTER_DATE=f"@{int(OLD)} +0000", GIT_AUTHOR_DATE=f"@{int(OLD)} +0000")
        self.git("commit", "-q", "--allow-empty", "-m", "old tip", env=env)
        self.git("push", "-q", "origin", "main")
        self.git("branch", "brand-new")
        it = self.find(self.scan(), "branch", "brand-new")
        self.assertEqual(it["class"], "KEEP-ACTIVE")

    def test_rebase_in_progress_protects_branch(self):
        wt = self.worktree("app-rebase", "rb")
        self.commit(wt, "README.md", "theirs\n")
        self.commit(self.repo, "README.md", "ours\n")
        subprocess.run(["git", "-C", str(wt), "rebase", "main"], env=self.env, capture_output=True, check=False)
        items = self.scan()
        self.assertEqual(self.find(items, "worktree", "app-rebase")["class"], "SKIP")
        self.assertFalse([i for i in items if i["kind"] == "branch" and i.get("branch") == "rb"])


class ApplyTests(Fixture):
    def merged_worktree(self):
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n")
        self.git("merge", "-q", "--no-ff", "feat", "-m", "merge feat")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        return wt

    def test_recommended_removes_merged_and_leaves_the_rest(self):
        wt = self.merged_worktree()
        dirty = self.worktree("app-dirty", "dirty")
        (dirty / "wip.txt").write_text("wip\n")
        self.scan()
        out = self.cli("apply", "--recommended").stdout
        self.assertIn("worktree removed, branch feat deleted", out)
        self.assertFalse(wt.exists())
        self.assertNotIn("feat", self.git("branch", "--list", "feat"))
        self.assertTrue((dirty / "wip.txt").exists())

    def test_dry_run_changes_nothing(self):
        wt = self.merged_worktree()
        self.scan()
        out = self.cli("apply", "--recommended", "--dry-run").stdout
        self.assertIn("would git worktree remove", out)
        self.assertTrue(wt.exists())

    def test_item_changed_since_scan_is_skipped(self):
        wt = self.merged_worktree()
        item = self.find(self.scan(), "worktree", "app-feat")
        (wt / "new.txt").write_text("started more work\n")
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("skipped: changed since scan", out)
        self.assertTrue((wt / "new.txt").exists())

    def test_needs_decision_worktree_never_forced_by_default(self):
        dirty = self.worktree("app-dirty", "dirty")
        (dirty / "wip.txt").write_text("wip\n")
        item = self.find(self.scan(), "worktree", "app-dirty")
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("git refused", out)
        self.assertTrue((dirty / "wip.txt").exists())

    def test_keep_active_is_refused(self):
        self.git("branch", "fresh")
        item = self.find(self.scan(), "branch", "fresh")
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("refused", out)
        self.assertIn("fresh", self.git("branch", "--list", "fresh"))

    def test_missing_worktree_keeps_unmerged_branch(self):
        wt = self.worktree("app-gone", "unique")
        self.commit(wt, "u.txt", "only here\n")
        shutil.rmtree(wt)
        items = self.scan()
        gone = self.find(items, "worktree", "app-gone")
        if os.name == "nt":
            self.assertEqual(gone["class"], "SKIP")
            self.cli("apply", "--recommended")
            self.assertIn("unique", self.git("branch", "--list", "unique"))
            return
        self.assertEqual(gone["class"], "REMOVE")
        self.assertEqual(self.find(items, "branch", "unique")["class"], "KEEP-ACTIVE")
        out = self.cli("apply", "--recommended").stdout
        self.assertIn("unregistered; branch unique kept", out)
        self.assertIn("unique", self.git("branch", "--list", "unique"))

    def test_force_removes_dirty_worktree_when_asked(self):
        dirty = self.worktree("app-dirty", "dirty")
        (dirty / "wip.txt").write_text("wip\n")
        item = self.find(self.scan(), "worktree", "app-dirty")
        out = self.cli("apply", "--force", str(item["id"])).stdout
        self.assertIn("worktree removed; branch dirty kept", out)
        self.assertFalse(dirty.exists())

    def test_detached_unique_commit_is_rescued(self):
        path = self.dev / "app-detached"
        self.git("worktree", "add", "-q", "--detach", str(path))
        self.commit(path, "d.txt", "detached work\n", old=True)
        self.age(path)
        head = self.git("rev-parse", "HEAD", cwd=path).strip()
        item = self.find(self.scan(), "worktree", "app-detached")
        self.assertEqual(item["class"], "NEEDS-DECISION")
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("detached HEAD saved as refs/agent-cleanup/", out)
        self.assertIn(head, self.git("for-each-ref", "refs/agent-cleanup/"))

    def test_squash_merged_branch_with_local_only_commits_is_rescued(self):
        self.git("checkout", "-q", "-b", "local")
        self.commit(self.repo, "l.txt", "local only\n", old=True)
        tip = self.git("rev-parse", "HEAD").strip()
        self.git("checkout", "-q", "main")
        self.git("merge", "--squash", "local")
        self.git("commit", "-q", "-m", "squash local")
        self.git("push", "-q", "origin", "main")
        item = self.find(self.scan(), "branch", "local")
        self.assertEqual(item["class"], "REMOVE")
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("local-only commits saved as refs/agent-cleanup/branches/local-", out)
        self.assertEqual(self.git("branch", "--list", "local").strip(), "")
        self.assertIn(tip, self.git("for-each-ref", "refs/agent-cleanup/"))

    def squash_merged_worktree(self):
        wt = self.worktree("app-feat", "feat")
        self.commit(wt, "feat.txt", "feature\n", old=True)
        self.git("merge", "--squash", "feat")
        self.git("commit", "-q", "-m", "squash feat")
        self.git("push", "-q", "origin", "main")
        self.age(wt)
        item = self.find(self.scan(), "worktree", "app-feat")
        self.assertEqual(item["class"], "REMOVE")
        return wt, item

    def test_failed_branch_rescue_removes_nothing(self):
        wt, item = self.squash_merged_worktree()
        self.git("update-ref", "refs/agent-cleanup/branches", "HEAD")  # blocks refs under it
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("failed: could not save feat as refs/agent-cleanup/branches/feat-", out)
        self.assertIn("nothing deleted", out)
        self.assertTrue(wt.exists())
        self.assertIn("feat", self.git("branch", "--list", "feat"))

    def test_unresolvable_branch_is_never_treated_as_pushed(self):
        with self.assertRaises(subprocess.CalledProcessError) as e:
            self.call("a.rescue_branch(sys.argv[1], 'no-such-branch')", str(self.repo))
        self.assertIn("could not resolve branch no-such-branch", e.exception.stderr)

    def test_failed_branch_delete_still_reports_rescue_ref(self):
        wt, item = self.squash_merged_worktree()
        lock = Path(self.git("rev-parse", "--git-path", "refs/heads/feat.lock").strip())
        lock = lock if lock.is_absolute() else self.repo / lock
        lock.write_text("")  # makes `git branch -D feat` fail
        out = self.cli("apply", str(item["id"])).stdout
        self.assertIn("worktree removed; branch feat kept", out)
        self.assertIn("local-only commits saved as refs/agent-cleanup/branches/feat-", out)
        self.assertFalse(wt.exists())

        self.git("worktree", "add", "-q", "-b", "local", str(self.dev / "tmp-wt"))
        self.commit(self.dev / "tmp-wt", "l.txt", "local only\n", old=True)
        self.git("worktree", "remove", str(self.dev / "tmp-wt"))
        self.git("merge", "--squash", "local")
        self.git("commit", "-q", "-m", "squash local")
        self.git("push", "-q", "origin", "main")
        branch = self.find(self.scan(), "branch", "local")
        self.assertEqual(branch["class"], "REMOVE")
        (lock.parent / "local.lock").write_text("")
        out = self.cli("apply", str(branch["id"])).stdout
        self.assertIn("failed: git refused", out)
        self.assertIn("local-only commits saved as refs/agent-cleanup/branches/local-", out)

    def rewrite_plan(self, plan):
        raw = json.dumps(plan).encode()
        self.plan_id = hashlib.sha256(raw).hexdigest()[:24]
        (self.tmp / "state/agent-cleanup" / f"{self.plan_id}.json").write_bytes(raw)

    def test_apply_requires_a_local_platform_plan(self):
        wt = self.merged_worktree()
        item = self.find(self.scan(), "worktree", str(wt))
        plan_file = self.tmp / "state/agent-cleanup" / f"{self.plan_id}.json"
        plan = json.loads(plan_file.read_text())
        self.assertEqual(plan.pop("platform"), sys.platform)
        for changes in ({}, {"platform": "other"}):
            self.rewrite_plan({**plan, **changes})
            result = self.cli("apply", str(item["id"]), check=False)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(wt.exists())

    def test_plan_without_recent_hours_still_applies(self):
        wt = self.merged_worktree()
        self.scan()
        plan_file = self.tmp / "state/agent-cleanup" / f"{self.plan_id}.json"
        plan = json.loads(plan_file.read_text())
        del plan["options"]["recent_hours"]
        self.rewrite_plan(plan)
        out = self.cli("apply", "--recommended").stdout
        self.assertIn("worktree removed, branch feat deleted", out)
        self.assertFalse(wt.exists())

    def test_remote_branch_needs_flag_and_lease(self):
        self.merged_worktree()
        self.git("push", "-q", "origin", "feat")
        items = self.scan("--remote")
        remote = self.find(items, "remote-branch", "feat")
        preview = self.cli("apply", "--remote", "--dry-run", str(remote["id"])).stdout
        self.assertIn("--force-with-lease=refs/heads/feat:" + remote["fingerprint"], preview)
        out = self.cli("apply", str(remote["id"])).stdout
        self.assertIn("needs --remote", out)
        # someone pushes to the branch after the scan: the lease must refuse
        other = self.tmp / "other"
        self.sh("git", "clone", "-q", "-b", "feat", str(self.origin), str(other))
        self.commit(other, "late.txt", "late\n")
        self.git("push", "-q", "origin", "feat", cwd=other)
        out = self.cli("apply", "--remote", str(remote["id"])).stdout
        self.assertIn("push refused", out)
        self.assertIn("feat", self.sh("git", "ls-remote", "--heads", str(self.origin), "feat"))

    def test_dirty_local_worktree_blocks_remote_even_in_batch(self):
        wt = self.merged_worktree()
        self.git("push", "-q", "origin", "feat")
        self.scan("--remote")
        (wt / "work").touch()
        result = self.cli("apply", "--remote", "--recommended")
        self.assertEqual(result.stdout.count("skipped"), 2, result.stdout)
        self.assertIn("feat", self.git("ls-remote", "--heads", "origin", "feat"))
        (wt / "work").unlink()
        self.age(wt)
        self.scan("--remote")
        self.assertIn("origin/feat deleted", self.cli("apply", "--remote", "--recommended").stdout)

    def test_remote_branch_deleted_when_unchanged(self):
        self.merged_worktree()
        self.git("push", "-q", "origin", "feat")
        remote = self.find(self.scan("--remote"), "remote-branch", "feat")
        out = self.cli("apply", "--remote", str(remote["id"])).stdout
        self.assertIn("origin/feat deleted", out)
        self.assertEqual("", self.sh("git", "ls-remote", "--heads", str(self.origin), "feat"))

    def test_trash_changed_after_scan_is_skipped(self):
        files = self.home / ".local/share/Trash/files"
        files.mkdir(parents=True)
        (files / "old.txt").write_text("x")
        out = self.cli("scan", "--json", "--min-size", "0", "--only", "trash").stdout
        item = json.loads(out)["items"][0]
        (files / "needed.txt").write_text("trashed after the scan")
        self.assertIn("changed since scan", self.cli("apply", str(item["id"])).stdout)
        self.assertTrue((files / "needed.txt").exists())

    def test_agent_data_spares_claude_memory(self):
        proj = self.home / ".claude/projects/-x"
        (proj / "memory").mkdir(parents=True)
        for f in (proj / "s.jsonl", proj / "memory" / "MEMORY.md"):
            f.write_text("x")
            os.utime(f, (OLD, OLD))
        out = self.cli("scan", "--json", "--min-size", "0", "--only", "agents").stdout
        item = json.loads(out)["items"][0]
        self.cli("apply", str(item["id"]))
        self.assertTrue((proj / "s.jsonl").exists())
        self.assertTrue((proj / "memory" / "MEMORY.md").exists())

    def test_build_output_needs_decision(self):
        proj = self.dev / "old-lib"
        for d in ("node_modules", "dist"):
            (proj / d).mkdir(parents=True)
        (proj / "package.json").write_text("{}")
        for p in (proj / "node_modules", proj / "dist", proj / "package.json", proj):
            os.utime(p, (OLD, OLD))
        items = self.scan()
        self.assertFalse([i for i in items if "old-lib" in i["path"] and i["kind"] == "build-output"])
        # dist outside git isn't unambiguous, so it is never offered; node_modules is
        self.assertEqual(self.find(items, "artifacts", "old-lib")["class"], "REMOVE")

    def test_bad_ids_rejected(self):
        self.scan()
        for ids in ("5-2", "1-999999999999", "0"):
            p = self.cli("apply", ids, check=False)
            self.assertEqual(p.returncode, 2)

    def test_artifacts_deleted(self):
        proj = self.dev / "old-site"
        (proj / "node_modules" / "a").mkdir(parents=True)
        (proj / "package.json").write_text("{}")
        for p in (proj / "node_modules/a", proj / "node_modules", proj / "package.json", proj):
            os.utime(p, (OLD, OLD))
        item = self.find(self.scan(), "artifacts", "old-site")
        self.assertEqual(item["size"], sum(item["path_sizes"].values()))
        self.cli("apply", str(item["id"]))
        self.assertFalse((proj / "node_modules").exists())
        self.assertTrue((proj / "package.json").exists())
        again = self.cli("apply", str(item["id"]))
        self.assertIn("skipped", again.stdout)
        self.assertIn("Freed about 0 B", again.stdout)


if __name__ == "__main__":
    unittest.main()
