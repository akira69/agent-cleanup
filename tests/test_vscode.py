"""VS Code Copilot sessions, using disposable Git worktrees and SQLite metadata."""
import json
import os
import sqlite3
import sys
from contextlib import closing

from test_agent_cleanup import Fixture


def file_uri(path):
    uri = path.as_uri()
    if os.name == "nt":  # VS Code stores a lowercase drive and percent-encoded colon.
        uri = uri.replace(path.drive, path.drive[0].lower() + "%3A")
    return uri


class VSCodeTests(Fixture):
    def setUp(self):
        super().setUp()
        self.env.update(USERPROFILE=str(self.home), APPDATA=str(self.home / "AppData/Roaming"))
        base = self.home / ".config"
        if sys.platform == "darwin":
            base = self.home / "Library/Application Support"
        elif os.name == "nt":
            base = self.home / "AppData/Roaming"
        self.code = base / "Code"
        self.wt = self.worktree("app.worktrees/task one", "agents/task")
        self.commit(self.wt, "feature", "merged")
        self.git("merge", "--ff-only", "agents/task")
        self.git("push", "-q", "origin", "main")
        self.metadata = {
            "copilot.worktree.path": file_uri(self.wt),
            "copilot.worktree.repositoryRoot": file_uri(self.repo),
            "copilot.worktree.branchName": "agents/task",
        }

    def session(self, name, **fields):
        path = self.code / "agentSessionData" / name / "session.db"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE session_metadata(key TEXT PRIMARY KEY, value TEXT)")
            db.executemany("INSERT INTO session_metadata VALUES (?, ?)", fields.items())
        return path

    def worktree_row(self):
        return self.find(self.scan("--recent-hours", "0"), "worktree", str(self.wt))

    def test_discover_without_root_and_prefer_active_session(self):
        self.session("older", **self.metadata, isArchived="true")
        self.session("live", **self.metadata, isArchived="")
        result = self.cli("scan", "--only", "git", "--json", "--all")
        row = self.find(json.loads(result.stdout)["items"], "worktree", str(self.wt))
        self.assertEqual(row["owner"], "VS Code Copilot")
        self.assertEqual(row["session_state"], "active")
        self.assertEqual(row["class"], "SKIP")

    def test_agent_scopes_do_not_include_unrelated_worktrees_or_global_cleanup(self):
        self.session("active", **self.metadata, isArchived="false")
        codex = self.home / ".codex/worktrees/task"
        codex.parent.mkdir(parents=True)
        self.git("worktree", "add", "-q", "-b", "cx", str(codex))
        self.worktree("unrelated", "unrelated")
        for agents, expected in ((["codex"], {codex}), (["copilot"], {self.wt}),
                                 (["codex", "copilot"], {codex, self.wt})):
            args = [arg for agent in agents for arg in ("--agent", agent)]
            result = self.cli("scan", "--repo", str(self.repo), "--json", "--all", *args)
            rows = json.loads(result.stdout)["items"]
            self.assertEqual({row["path"] for row in rows if row["kind"] != "session-storage"},
                             set(map(str, expected)))
            if "copilot" in agents:
                self.assertEqual(self.find(rows, "worktree", str(self.wt))["class"], "SKIP")

    def test_scoped_scan_keeps_cross_client_pins(self):
        codex = self.home / ".codex/worktrees/task"
        codex.parent.mkdir(parents=True)
        self.git("worktree", "add", "-q", "-b", "cx", str(codex))
        (codex / "draft").touch()
        row = self.find(self.scan("--only", "git", "--agent", "codex"), "worktree", str(codex))
        self.assertEqual(row["class"], "NEEDS-DECISION")
        self.env["CODEX_HOME"] = str(self.home / "other")
        self.assertIn("skipped", self.cli("apply", "--force", str(row["id"])).stdout)
        del self.env["CODEX_HOME"]
        self.session("new", **{**self.metadata, "copilot.worktree.path": file_uri(codex),
                               "copilot.worktree.branchName": "cx"}, isArchived="false")
        result = self.cli("apply", "--force", str(row["id"]))
        self.assertIn("skipped", result.stdout)
        self.assertTrue((codex / "draft").exists())

    def test_unknown_state_and_unrelated_database_in_custom_profile(self):
        self.code = self.tmp / "custom profile"
        self.env["AGENT_CLEANUP_VSCODE_USER"] = str(self.code / "User")
        with closing(sqlite3.connect(self.session("other"))) as db:
            db.execute("ALTER TABLE session_metadata RENAME TO other")
        self.session("unknown", **self.metadata)
        row = self.worktree_row()
        self.assertEqual(row["session_state"], "unknown")
        self.assertEqual(row["class"], "SKIP")

    def test_corrupt_session_blocks_scan_and_apply(self):
        row = self.worktree_row()
        path = self.session("damaged")
        for content in (b"invalid database", b""):
            path.write_bytes(content)
            for args in (("scan", "--only", "artifacts"), ("apply", str(row["id"]), "--force")):
                with self.subTest(content=content, command=args[0]):
                    result = self.cli(*args, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(str(path), result.stderr + result.stdout)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertTrue(self.wt.exists())

    def test_unreadable_recent_workspace_mapping_blocks_apply(self):
        self.age(self.wt)
        row = self.find(self.scan(), "worktree", str(self.wt))
        self.assertEqual(row["class"], "REMOVE")
        workspace = self.code / "User/workspaceStorage/id"
        (workspace / "chatSessions").mkdir(parents=True)
        (workspace / "workspace.json").write_text("{")
        result = self.cli("apply", str(row["id"]))
        self.assertIn("workspace.json", result.stdout)
        self.assertTrue(self.wt.exists())

    def test_exclusive_session_lock_blocks_apply(self):
        row = self.worktree_row()
        path = self.session("locked")
        with closing(sqlite3.connect(path)) as db:
            db.execute("BEGIN EXCLUSIVE")
            result = self.cli("apply", str(row["id"]), "--force", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(str(path), result.stderr + result.stdout)
            self.assertTrue(self.wt.exists())

    def test_lost_session_blocks_worktree_contents(self):
        path = self.session("done", **self.metadata, isArchived="true")
        (self.repo / ".git/info/exclude").write_text("node_modules/\ndist/\n")
        nested = self.wt / "src"
        nested.mkdir()
        targets = {"artifacts": "node_modules", "build-output": "dist",
                   "backup": "project-backup", "archive": "bundle.zip"}
        for kind, name in targets.items():
            target = nested / name
            if kind == "archive":
                target.touch()
            else:
                target.mkdir()
        items = self.scan("--only", "artifacts,archives", "--stale-days", "0", "--depth", "4")
        rows = [self.find(items, kind, str(self.wt)) for kind in targets]
        for row in rows:
            self.assertEqual(row["session_state"], "archived")
            self.assertNotEqual(row["class"], "SKIP")
        path.unlink()
        result = self.cli("apply", *(str(row["id"]) for row in rows), "--force")
        self.assertIn("skipped", result.stdout)
        for name in targets.values():
            self.assertTrue((nested / name).exists())

    def test_active_session_blocks_artifacts_even_without_git_scan(self):
        (self.repo / ".git/info/exclude").write_text("node_modules/\n")
        modules = self.wt / "node_modules"
        modules.mkdir()
        (modules / "fixture").touch()
        options = ("--only", "artifacts", "--stale-days", "0")
        row = self.find(self.scan(*options), "artifacts", str(self.wt))
        self.assertEqual(row["class"], "REMOVE")
        self.session("live", **self.metadata, isArchived="false")
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        self.assertTrue(modules.exists())
        self.assertEqual(self.find(self.scan(*options), "artifacts", str(self.wt))["class"], "SKIP")

    def test_never_infer_ownership_from_folder_or_wrong_git_identity(self):
        self.session("ordinary", **{"copilot.workingDirectory": file_uri(self.wt)})
        self.session("remote", **{"copilot.worktree.path": "vscode-remote://host/project"})
        row = self.worktree_row()
        self.assertNotIn("owner", row)
        for key, value in (("repositoryRoot", file_uri(self.origin)), ("branchName", "other")):
            with self.subTest(key=key):
                db = self.session(key, **{**self.metadata, "copilot.worktree." + key: value})
                row = self.worktree_row()
                self.assertNotIn("owner", row)
                self.assertEqual(row["class"], "SKIP")
                db.unlink()

    def test_recheck_archived_worktree_after_reactivation_or_lost_metadata(self):
        path = self.session("done", **self.metadata, isArchived="1")
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
        row = self.worktree_row()
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(row["session_state"], "archived")
        self.assertEqual(row["class"], "REMOVE")
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE session_metadata SET value='' WHERE key='isArchived'")
            db.commit()
            self.assertIn("skipped", self.cli("apply", str(row["id"]), "--force").stdout)
            self.assertTrue(self.wt.exists())
        path.unlink()
        self.assertIn("skipped", self.cli("apply", str(row["id"]), "--force").stdout)
        self.assertTrue(self.wt.exists())
