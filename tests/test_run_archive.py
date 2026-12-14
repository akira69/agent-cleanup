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
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/cleanup/scripts"
sys.path.insert(0, str(SCRIPTS))
import agent_cleanup as cleanup
import run_archive as archive


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "runs"
        self.root.mkdir()
        home = str(self.root.parent)
        env = patch.dict(os.environ, HOME=home, USERPROFILE=home, APPDATA=home, XDG_CONFIG_HOME=home,
                         GIT_CONFIG_COUNT="0", GIT_CONFIG_NOSYSTEM="1",
                         AGENT_CLEANUP_PROTECT="", AGENT_CLEANUP_VSCODE_USER=str(self.root.parent / "Code/User"))
        env.start()
        self.addCleanup(env.stop)
        profile = patch.object(cleanup, "HOME", self.root.parent)
        profile.start()
        self.addCleanup(profile.stop)
        self.dest = self.root.parent / "nas"
        self.dest.mkdir()
        self.opts = Namespace(runs=self.root, destination=self.dest, move=True, days=7, keep=2)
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

    def move(self, idle=lambda run: True):
        with patch.object(archive, "volume", return_value=("mount", -1, 12)), \
                patch.object(archive, "idle", side_effect=idle):
            return archive.command(self.opts)

    def activate_workspace(self):
        workspace = self.root.parent / "Code/User/workspaceStorage/id"
        (workspace / "chatSessions").mkdir(parents=True)
        (workspace / "workspace.json").write_text(json.dumps({"folder": self.root.as_uri()}))

    def link_run(self, link):
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.old), str(link))
        else:
            link.symlink_to(self.old / "log.txt")

    @unittest.skipUnless(os.name == "nt", "requires Windows junctions")
    def test_junction_in_runs_path(self):
        import _winapi

        link = self.root.parent / "junction"
        _winapi.CreateJunction(str(self.root), str(link))
        self.opts.move = False
        for path in (link, link / self.old.name):
            self.opts.runs = path
            with self.assertRaises(ValueError):
                archive.check_windows_path(path)
            self.assertEqual(archive.command(self.opts), 1)

    def test_protected_paths_excluded_from_preview_and_move(self):
        self.third_run()
        for pin in (self.old, self.old / "log.txt", self.root, self.new):
            with patch.dict(os.environ, AGENT_CLEANUP_PROTECT=str(pin)), redirect_stdout(StringIO()) as out:
                self.opts.move = False
                self.assertEqual(archive.command(self.opts), 0)
                self.assertIn("0 candidate(s)", out.getvalue())
                self.opts.move = True
                self.assertEqual(self.move(), 0)
                self.assertTrue(self.old.exists())
        self.activate_workspace()
        self.opts.move = False
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(archive.command(self.opts), 0)
            self.assertIn("0 candidate(s)", out.getvalue())
        self.assertFalse(list(self.dest.iterdir()))

    def test_new_workspace_pin_before_removal(self):
        self.third_run()

        def idle(run):
            if any(self.dest.iterdir()):
                self.activate_workspace()
            return True

        self.assertEqual(self.move(idle), 0)
        self.assertTrue(list(self.dest.glob("*/receipt.json")))
        self.assertTrue(self.old.exists())

    def test_unreadable_session_data_stops_move(self):
        self.third_run()
        db = self.root.parent / "Code/agentSessionData/id/session.db"

        def idle(run):
            if any(self.dest.iterdir()):
                db.parent.mkdir(parents=True)
                db.write_bytes(b"invalid database")
            return True

        self.assertEqual(self.move(idle), 1)
        self.assertTrue(db.exists())
        self.assertTrue(self.old.exists())

    def test_new_link_in_unmarked_sibling_before_removal(self):
        self.third_run()
        link = self.root / "scratch/nested/link"
        link.parent.mkdir(parents=True)
        os.utime(link.parent, (1, 1))

        def idle(run):
            if any(self.dest.iterdir()):
                self.link_run(link)
            return True

        self.assertEqual(self.move(idle), 0)
        self.assertTrue(link.exists())

    def test_late_changes_to_source_or_retention_floor(self):
        self.third_run()
        for run in (self.old, self.new):
            with self.subTest(run=run):
                snapshots = set(self.dest.iterdir())

                def idle(path, snapshots=snapshots, run=run):
                    if set(self.dest.iterdir()) != snapshots:
                        (run / ".active").touch()
                    return True

                self.assertEqual(self.move(idle), 0)
                self.assertTrue(self.old.exists())
                (run / ".active").unlink()
                self.age()

    def test_one_full_inventory_for_multiple_moves(self):
        self.third_run()
        others = [self.root / name for name in ("older", "oldest")]
        for path in others:
            shutil.copytree(self.old, path)
        with patch.object(archive, "inspect_runs", wraps=archive.inspect_runs) as inventory:
            self.assertEqual(self.move(), 0)
            inventory.assert_called_once()
        self.assertEqual(set(self.root.iterdir()), {self.new, self.root / "third"})
        self.assertEqual(len(list(self.dest.glob("*/receipt.json"))), 3)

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
        self.assertNotEqual(subprocess.run(args + ["--move"], capture_output=True, check=False).returncode, 0)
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
        self.link_run(self.new / "dep")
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
            remote, expected = archive.store(self.old, entries, self.dest, "test")
        receipt = json.loads((remote.parent / "receipt.json").read_text())
        self.assertEqual(receipt["sha256"], expected)
        self.assertEqual(expected, archive.digest(remote))
        with tarfile.open(remote) as package:
            self.assertEqual(package.extractfile("old/log.txt").read(), b"hello")
        archive.remove_verified(entries)
        self.assertFalse(self.old.exists())

    def test_corruption_and_late_write(self):
        entries = archive.inspect_runs(self.root)[self.old]
        with patch.object(archive, "volume", return_value="test"), \
                patch.object(archive, "digest", side_effect=["local", "corrupt"]), self.assertRaises(ValueError):
            archive.store(self.old, entries, self.dest, "test")
        self.assertTrue((self.old / "log.txt").exists())
        (self.old / "log.txt").write_text("new work")
        with self.assertRaises(ValueError):
            archive.remove_verified(entries)
        self.assertEqual((self.old / "log.txt").read_text(), "new work")

    def test_move_rechecks_after_publication(self):
        self.third_run()
        self.assertEqual(self.move([True, False]), 0)
        self.assertTrue(self.old.exists())
        self.assertEqual(self.move(), 0)
        self.assertFalse(self.old.exists())
        self.assertTrue(self.new.exists())

    def test_archive_changed_during_final_idle_check(self):
        self.third_run()

        def corrupt(run):
            for package in self.dest.glob("*/run.tar.gz"):
                package.write_bytes(b"corrupt")
            return True

        self.assertEqual(self.move(corrupt), 1)
        self.assertTrue((self.old / "log.txt").exists())

    def test_receipt_changed_after_publish(self):
        self.third_run()
        store = archive.store

        def tamper(*args):
            remote, expected = store(*args)
            manifest = remote.parent / "receipt.json"
            receipt = {}
            if replace_both:
                remote.write_bytes(b"replacement")
                receipt = json.loads(manifest.read_text())
                receipt["sha256"] = archive.digest(remote)
            manifest.write_text(json.dumps(receipt))
            return remote, expected

        for replace_both in (False, True):
            with self.subTest(replace_both=replace_both), patch.object(archive, "store", tamper):
                self.assertEqual(self.move(), 1)
                self.assertTrue(self.old.exists())

    def test_tracked_output_is_protected(self):
        subprocess.run(["git", "init", "-q", str(self.root.parent)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "old/log.txt"], check=True)
        self.assertNotIn(self.old, archive.inspect_runs(self.root))
