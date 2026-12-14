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

    def test_unknown_state_and_bad_database_in_custom_profile(self):
        self.code = self.tmp / "custom profile"
        self.env["AGENT_CLEANUP_VSCODE_USER"] = str(self.code / "User")
        self.session("damaged").write_bytes(b"invalid database")
        self.session("unknown", **self.metadata)
        row = self.worktree_row()
        self.assertEqual(row["session_state"], "unknown")
        self.assertEqual(row["class"], "SKIP")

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
        row = self.worktree_row()
        self.assertEqual(row["session_state"], "archived")
        self.assertEqual(row["class"], "REMOVE")
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("UPDATE session_metadata SET value='' WHERE key='isArchived'")
            db.commit()
            self.assertIn("skipped", self.cli("apply", str(row["id"]), "--force").stdout)
            self.assertTrue(self.wt.exists())
        path.unlink()
        self.assertIn("skipped", self.cli("apply", str(row["id"]), "--force").stdout)
        self.assertTrue(self.wt.exists())
