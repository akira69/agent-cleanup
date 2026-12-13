"""Native Windows integration tests. All destructive actions use disposable fixtures."""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import uuid
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cleanup/scripts"
sys.path.insert(0, str(SCRIPTS))
import agent_cleanup as cleanup
import run_archive as archive


@unittest.skipUnless(os.name == "nt", "Windows only")
class WindowsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "my project é"
        self.project.mkdir()

    def test_git_paths_and_vscode_pin(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.assertTrue(cleanup.owned_checkout(self.project, self.project))
        self.assertEqual(cleanup.worktrees(self.project)[0]["path"], str(self.project))
        workspace = self.root / "Code/User/workspaceStorage/id"
        (workspace / "chatSessions").mkdir(parents=True)
        (workspace / "workspace.json").write_text(json.dumps({"folder": self.project.as_uri()}))
        with patch.dict(os.environ, APPDATA=str(self.root)):
            self.assertIn(self.project, cleanup.protected_paths(Namespace()))

    def test_junction_and_busy_directory(self):
        import _winapi

        self.assertTrue(archive.idle(self.project))
        with subprocess.Popen([sys.executable, "-c", "print('ready', flush=True); input()"],
                              cwd=self.project, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), b"ready")
                self.assertFalse(archive.idle(self.project))
            finally:
                child.communicate(b"\n")
        link = self.root / "junction"
        _winapi.CreateJunction(str(self.project), str(link))
        self.assertFalse(archive.idle(link))
        self.assertFalse(archive.idle(self.root))
        self.assertNotIn(str(link), [root for root, _, _ in cleanup.walk_tree(self.root)])

    def test_named_stream_pins_run(self):
        target = self.project / "log"
        target.touch()
        self.assertTrue(archive.idle(self.project))
        Path(str(target) + ":notes").write_bytes(b"keep")
        self.assertFalse(archive.idle(self.project))

    def test_apply_locked_then_unlocked(self):
        target = self.project / "backup.zip"
        target.write_bytes(b"fixture")
        old = time.time() - 60 * 86400
        os.utime(target, (old, old))
        env = dict(os.environ, USERPROFILE=str(self.root), XDG_STATE_HOME=str(self.root / "state"),
                   APPDATA=str(self.root), CODEX_HOME=str(self.root / "codex"), PYTHONUTF8="1")
        cli = [sys.executable, str(SCRIPTS / "agent_cleanup.py")]
        scan = subprocess.run([*cli, "scan", "--only", "archives", "--root", str(self.project),
                               "--min-size", "0", "--json"], env=env, capture_output=True, check=True)
        item, = json.loads(scan.stdout)["items"]
        self.assertEqual(item["path"], str(target))
        apply = [*cli, "apply", str(item["id"])]
        with target.open("rb"):
            self.assertEqual(subprocess.run(apply, env=env, check=False).returncode, 1)
        self.assertTrue(target.exists())
        subprocess.run(apply, env=env, check=True)
        self.assertFalse(target.exists())

    @unittest.skipUnless(os.getenv("AGENT_CLEANUP_TEST_SHARE"), "requires a disposable SMB test folder")
    def test_smb_round_trip(self):
        for name in ("old", "second", "newest"):
            run = self.project / name
            run.mkdir()
            (run / ".archive-ready").touch()
        old = self.project / "old"
        (old / "log.txt").write_bytes(b"fixture")
        stamp = time.time() - 10 * 86400
        for path in [*old.iterdir(), old]:
            os.utime(path, (stamp, stamp))
        dest = Path(os.environ["AGENT_CLEANUP_TEST_SHARE"]) / ("cleanup-test-" + uuid.uuid4().hex)
        dest.mkdir()
        self.addCleanup(shutil.rmtree, dest)
        opts = Namespace(runs=self.project, destination=dest, move=True, days=7, keep=2)
        self.assertEqual(archive.command(opts), 0)
        self.assertFalse(old.exists())
        package, = dest.glob("*/run.tar.gz")
        with tarfile.open(package) as data:
            self.assertEqual(data.extractfile("old/log.txt").read(), b"fixture")
