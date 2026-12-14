"""Executable selection and automatic worktree discovery use disposable paths."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/cleanup/scripts"))
import agent_cleanup as cleanup
import run_archive as archive


class ToolTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name).resolve()
        self.bin = self.root / "trusted bin"
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.bin.mkdir()

    def stub(self, folder, name):
        path = folder / (name + (".exe" if os.name == "nt" else ""))
        path.touch()
        path.chmod(0o700)
        return str(path)

    def test_resolve_before_changing_directory(self):
        self.stub(self.repo, "gh")
        expected = self.stub(self.bin, "gh")
        search = os.pathsep.join(("", ".", str(Path.cwd()), str(self.repo), str(self.bin)))
        with patch.dict(os.environ, PATH=search), patch.object(subprocess, "run") as start:
            cleanup.run(["gh", "pr", "list"], cwd=self.repo)
            self.assertEqual(start.call_args.args[0], [expected, "pr", "list"])
            self.assertFalse(start.call_args.kwargs.get("shell"))
            self.assertEqual(start.call_args.kwargs["env"]["PATH"], str(self.bin))

    def test_refuse_unknown_or_substituted_program(self):
        first = self.stub(self.repo, "docker")
        self.stub(self.bin, "docker")
        self.stub(self.bin, "unlisted")
        with patch.dict(os.environ, PATH=str(self.bin)), patch.object(subprocess, "run") as start:
            for program in (first, "unlisted", "./git"):
                self.assertIsNone(cleanup.run([program, "status"]))
            start.assert_not_called()

    def test_git_directory_alias_and_trailing_separator(self):
        self.stub(self.repo, "git")
        expected = self.stub(self.bin, "git")
        search = os.pathsep.join((str(self.repo / ".." / self.repo.name), str(self.bin) + os.sep))
        with patch.dict(os.environ, PATH=search), patch.object(subprocess, "run") as start:
            cleanup.run(["git", "-C", str(self.repo), "status"])
            self.assertEqual(start.call_args.args[0][0], expected)

    def test_working_directory_alias_cannot_supply_git(self):
        alias = self.root / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.repo), str(alias))
        else:
            alias.symlink_to(self.repo, target_is_directory=True)
        self.stub(self.repo, "git")
        with patch.dict(os.environ, PATH=str(alias)), patch.object(subprocess, "run") as start:
            self.assertIsNone(cleanup.run(["git", "-C", str(self.repo), "status"]))
            start.assert_not_called()

    def test_no_implicit_lookup_when_path_is_unusable(self):
        with patch.dict(os.environ, PATH=os.pathsep.join(("", ".", "bin"))), \
                patch.object(subprocess, "run") as start:
            self.assertIsNone(cleanup.run(["git", "status"]))
            self.assertIsNone(cleanup.worktree_state(self.repo)[0])
            (self.repo / ".git").mkdir()
            with self.assertRaises(FileNotFoundError):
                archive.inspect_runs(self.repo)
            if os.name != "nt":
                with self.assertRaises(FileNotFoundError):
                    archive.idle(self.repo)
            start.assert_not_called()

    def test_git_status_and_archive_checks_use_absolute_programs(self):
        git = self.stub(self.bin, "git")
        lsof = self.stub(self.bin, "lsof")
        (self.repo / ".git").mkdir()
        with patch.dict(os.environ, PATH=str(self.bin)), patch.object(subprocess, "run") as start:
            start.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            self.assertEqual(cleanup.worktree_state(self.repo)[0], 0)
            self.assertEqual(start.call_args.args[0][0], git)
            archive.inspect_runs(self.repo)
            self.assertEqual(start.call_args.args[0][0], git)
            if os.name != "nt":
                archive.idle(self.repo)
                self.assertEqual(start.call_args.args[0][0], lsof)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux Vibe Kanban default")
    def test_vibe_discovery_requires_private_owned_directories(self):
        vibe = self.root / "vibe-kanban/worktrees"
        vibe.mkdir(parents=True)
        with patch.dict(cleanup.AGENT_WORKTREE_ROOTS, {"vibe-kanban": str(vibe)}):
            def selected():
                return cleanup.in_agent_scope(vibe / "task", self.repo, ["vibe-kanban"], {})

            for directory in (vibe, vibe.parent):
                directory.chmod(0o700)
            self.assertTrue(selected())
            for directory in (vibe, vibe.parent):
                directory.chmod(0o777)
                self.assertFalse(selected())
                row = {"kind": "worktree", "path": str(vibe / "task"), "repo": str(self.repo), "key": "key"}
                with patch.object(cleanup, "RepoScan", side_effect=AssertionError("unsafe Vibe root")):
                    self.assertIsNone(cleanup.recheck(row, None))
                directory.chmod(0o700)
            with patch.object(os, "getuid", return_value=os.getuid() + 1):
                self.assertFalse(selected())
            vibe.rmdir()
            vibe.symlink_to(self.repo, target_is_directory=True)
            self.assertFalse(selected())
