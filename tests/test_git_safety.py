"""Git cleanup regressions using disposable repositories."""
import os

from test_agent_cleanup import Fixture


class GitSafetyTests(Fixture):
    def test_force_rejects_same_path_edits_with_same_size_and_mtime(self):
        self.commit(self.repo, ".gitignore", "private/\n")
        paths = []
        for branch, name in (("tracked", "README.md"), ("new", "notes/new file"),
                             ("ignored", "private/notes"), ("staged", "README.md")):
            wt = self.worktree("wt-" + branch, branch)
            path = wt / name
            path.parent.mkdir(exist_ok=True)
            if branch == "staged":
                path.write_bytes(b"first")
                self.git("add", name, cwd=wt)
            path.write_bytes(b"draft")
            paths.append(path)
        rows = [i for i in self.scan("--only", "git") if i["class"] == "NEEDS-DECISION"]
        self.assertEqual(len(rows), len(paths))
        for path in paths:
            stamp = path.stat().st_mtime_ns
            path.write_bytes(b"other")
            if path.parent.name == "wt-staged":
                self.git("add", path.name, cwd=path.parent)
                path.write_bytes(b"draft")  # Only the staged content has changed.
            os.utime(path, ns=(stamp, stamp))
        result = self.cli("apply", "--force", *(str(i["id"]) for i in rows))
        self.assertEqual(result.stdout.count("skipped"), len(paths), result.stdout)
        for path in paths:
            self.assertTrue(path.exists(), path)

    def test_ignored_build_output_in_merged_worktree_needs_review(self):
        names = ("build", "dist", "out", "coverage", ".output", ".venv", "venv")
        self.commit(self.repo, ".gitignore", "".join(f"{name}/\n" for name in names))
        wt = self.worktree("wt-release", "release-files")
        self.commit(wt, "feature", "done")
        self.git("merge", "--ff-only", "release-files")
        self.git("push", "-q", "origin", "main")
        for name in names:
            (wt / name).mkdir()
            (wt / name / "release.log").write_text("important")
        row = self.find(self.scan("--only", "git", "--recent-hours", "0"), "worktree", str(wt))
        self.assertEqual(row["class"], "NEEDS-DECISION")
        self.assertIn(f"{len(names)} ignored", row["note"])
        self.cli("apply", "--recommended")
        self.assertTrue((wt / "dist/release.log").exists())

    def test_incomplete_ignored_inventory_blocks_force(self):
        self.commit(self.repo, ".gitignore", "private/\n")
        wt = self.worktree("wt-private", "private")
        (wt / "private").mkdir()
        notes = wt / "private/notes"
        notes.write_text("keep")
        row = self.find(self.scan("--only", "git"), "worktree", str(wt))
        self.assertEqual(row["class"], "NEEDS-DECISION")
        self.env["AGENT_CLEANUP_TREE_LIMIT"] = "1"
        result = self.cli("apply", "--force", str(row["id"]))
        self.assertIn("skipped", result.stdout)
        self.assertTrue(notes.exists())
        self.assertEqual(self.find(self.scan("--only", "git"), "worktree", str(wt))["class"], "SKIP")
