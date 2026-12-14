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
import run_archive as archive


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "runs"
        self.root.mkdir()
        self.dest = self.root.parent / "nas"
        self.dest.mkdir()
        self.old = self.root / "old"
        self.new = self.root / "new"
        for run in (self.old, self.new):
            run.mkdir()
            (run / ".archive-ready").touch()
            (run / "log.txt").write_text("hello")
        self.age()

    def age(self):
        past = time.time() - 12 * 86400
        for path in [*self.old.iterdir(), self.old]:
            os.utime(path, (past, past))

    def third_run(self):
        third = self.root / "third"
        third.mkdir()
        (third / ".archive-ready").touch()

    def test_retention_floor_and_order(self):
        for days, keep in ((6, 2), (7, 1)):
            opts = Namespace(runs=self.root, destination=self.dest, move=True, days=days, keep=keep)
            self.assertEqual(archive.command(opts), 1)
        for age in (1, 9, 10, 20):
            run = self.root / str(age)
            run.mkdir()
            (run / ".archive-ready").touch()
            stamp = time.time() - age * 86400
            for path in (run, run / ".archive-ready"):
                os.utime(path, (stamp, stamp))
        for path in (self.new, self.old):
            (path / ".keep").touch()
        self.assertEqual([p.name for p in archive.candidates(self.root, 7, 2)], ["10", "20"])

    def test_cli_preview_and_unmounted_destination(self):
        self.third_run()
        args = [sys.executable, str(SCRIPTS / "agent_cleanup.py"), "archive",
                "--runs", str(self.root), "--destination", str(self.dest), "--keep", "2"]
        result = subprocess.run(args, capture_output=True, text=True, check=True)
        self.assertIn(str(self.old), result.stdout)
        self.assertNotIn(str(self.new), result.stdout)
        self.assertNotEqual(subprocess.run(args + ["--move"], capture_output=True).returncode, 0)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertTrue(self.old.exists())

    def test_retention_and_pins(self):
        self.assertFalse(archive.candidates(self.root, 7, 2))
        for name in (".keep", ".active", ".git"):
            marker = self.old / name
            marker.touch()
            self.age()
            self.assertFalse(archive.candidates(self.root, 7, 1))
            marker.unlink()
        self.age()
        self.assertIn(self.old, archive.candidates(self.root, 7, 1))
        try:
            (self.new / "dep").symlink_to(self.old / "log.txt")
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:
                raise
            self.skipTest("Windows symlink privilege unavailable")
        self.assertNotIn(self.old, archive.inspect_runs(self.root))

    @unittest.skipUnless(sys.platform == "darwin", "requires a macOS resource fork")
    def test_resource_fork_pins_run(self):
        self.assertIn(self.old, archive.inspect_runs(self.root))
        (self.old / "log.txt/..namedfork/rsrc").write_bytes(b"keep")
        self.assertNotIn(self.old, archive.inspect_runs(self.root))

    @unittest.skipUnless(os.getenv("AGENT_CLEANUP_TEST_SHARE"), "requires a separate test volume")
    def test_mounted_round_trip(self):
        self.third_run()
        dest = Path(os.environ["AGENT_CLEANUP_TEST_SHARE"]) / ("cleanup-test-" + uuid.uuid4().hex)
        dest.mkdir()
        self.addCleanup(shutil.rmtree, dest)
        opts = Namespace(runs=self.root, destination=dest, move=True, days=7, keep=2)
        self.assertEqual(archive.command(opts), 0)
        self.assertFalse(self.old.exists())
        self.assertTrue(self.new.exists())
        package, = dest.glob("*/run.tar.gz")
        with tarfile.open(package) as data:
            self.assertEqual(data.extractfile("old/log.txt").read(), b"hello")

    def test_verified_round_trip(self):
        entries = archive.inspect_runs(self.root)[self.old]
        with patch.object(archive, "volume", return_value="test"):
            remote = archive.store(self.old, entries, self.dest, "test")
        receipt = json.loads((remote.parent / "receipt.json").read_text())
        self.assertEqual(receipt["sha256"], archive.digest(remote))
        with tarfile.open(remote) as package:
            self.assertEqual(package.extractfile("old/log.txt").read(), b"hello")
        archive.remove_verified(entries)
        self.assertFalse(self.old.exists())

    def test_corruption_and_late_write(self):
        entries = archive.inspect_runs(self.root)[self.old]
        with patch.object(archive, "volume", return_value="test"), \
                patch.object(archive, "digest", side_effect=["local", "corrupt"]):
            with self.assertRaises(ValueError):
                archive.store(self.old, entries, self.dest, "test")
        self.assertTrue((self.old / "log.txt").exists())
        (self.old / "log.txt").write_text("new work")
        with self.assertRaises(ValueError):
            archive.remove_verified(entries)
        self.assertEqual((self.old / "log.txt").read_text(), "new work")

    def test_move_rechecks_after_publication(self):
        self.third_run()
        opts = Namespace(runs=self.root, destination=self.dest, move=True, days=7, keep=2)
        with patch.object(archive, "volume", return_value=("mount", -1, 12)), \
                patch.object(archive, "idle", side_effect=[True, False]):
            self.assertEqual(archive.command(opts), 0)
        self.assertTrue(self.old.exists())
        with patch.object(archive, "volume", return_value=("mount", -1, 12)), \
                patch.object(archive, "idle", return_value=True):
            self.assertEqual(archive.command(opts), 0)
        self.assertFalse(self.old.exists())
        self.assertTrue(self.new.exists())

    def test_receipt_changed_after_publish(self):
        self.third_run()
        opts = Namespace(runs=self.root, destination=self.dest, move=True, days=7, keep=2)
        store = archive.store

        def tamper(*args):
            remote = store(*args)
            (remote.parent / "receipt.json").write_text("{}")
            return remote

        with patch.object(archive, "volume", return_value=("mount", -1, 12)), \
                patch.object(archive, "idle", return_value=True), patch.object(archive, "store", tamper):
            self.assertEqual(archive.command(opts), 1)
        self.assertTrue(self.old.exists())

    def test_tracked_output_is_protected(self):
        subprocess.run(["git", "init", "-q", str(self.root.parent)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "old/log.txt"], check=True)
        self.assertNotIn(self.old, archive.inspect_runs(self.root))
