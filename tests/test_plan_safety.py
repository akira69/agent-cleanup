"""Safety regressions for approvals shared by concurrent clients."""
import json
import os
import sys
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_agent_cleanup import OLD, SCRIPT, Fixture

sys.path.insert(0, str(SCRIPT.parent))
import agent_cleanup as cleanup


class PlanTests(Fixture):
    def old_file(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
        os.utime(path, (OLD, OLD))
        return path

    def test_epoch_archive_and_expired_plan(self):
        target = self.old_file(self.dev / "old.zip")
        os.utime(target, (0, 0))
        row = self.find(self.scan("--only", "archives"), "archive", str(target))
        with patch.object(cleanup, "STATE_DIR", self.tmp / "state/agent-cleanup"), \
                patch.object(cleanup.time, "time", return_value=cleanup.NOW + 25 * 3600):
            self.assertEqual(cleanup.main(["apply", "--plan", self.plan_id, str(row["id"])]), 2)
        self.assertTrue(target.exists())

    def test_concurrent_scans_cannot_retarget_ids(self):
        files = [self.old_file(self.dev / name / "one.zip") for name in ("first", "second")]

        def scan(path):
            result = self.sh(sys.executable, str(SCRIPT), "scan", "--only", "archives", "--json",
                             "--min-size", "0", "--root", str(path.parent), cwd=self.tmp)
            return json.loads(result)["plan_id"]

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(scan, files)
        self.assertNotEqual(first, second)
        self.assertEqual(self.cli("apply", "1", "--plan", first).returncode, 0)
        self.assertFalse(files[0].exists())
        self.assertTrue(files[1].exists())
        plan = self.tmp / "state/agent-cleanup" / f"{second}.json"
        plan.write_bytes(plan.read_bytes() + b" ")
        self.assertEqual(self.cli("apply", "1", "--plan", second, check=False).returncode, 2)
        self.assertTrue(files[1].exists())

    def test_root_inside_checkout_never_treated_as_non_git(self):
        target = self.old_file(self.repo / "sub/node_modules/source")
        self.git("add", "sub/node_modules/source")
        for folder in (target.parent, target.parent.parent):
            os.utime(folder, (OLD, OLD))
        rows = self.scan("--root", str(self.repo), "--only", "artifacts")
        self.assertFalse(any(str(target.parent) in i.get("paths", []) for i in rows))

    def test_staged_archive_and_changed_backup_survive(self):
        archive = self.old_file(self.repo / "release.zip")
        file = self.old_file(self.dev / "project-backup/data")
        os.utime(file.parent, (OLD, OLD))
        rows = self.scan("--only", "archives")
        self.assertEqual(len(rows), 2)
        self.git("add", archive.name)
        file.write_bytes(b"replaced")
        os.utime(file, (OLD, OLD))
        result = self.cli("apply", "1", "2")
        self.assertEqual(result.stdout.count("skipped"), 2, result.stdout)
        self.assertTrue(archive.exists() and file.exists())
        self.env["AGENT_CLEANUP_TREE_LIMIT"] = "1"
        self.assertFalse(self.scan("--only", "archives"))

    def test_replaced_release_with_preserved_timestamp_survives(self):
        self.commit(self.repo, ".gitignore", "dist/\n", old=True)
        release = self.old_file(self.repo / "dist/release.zip")
        self.age(self.repo)
        row = self.find(self.scan("--only", "artifacts"), "build-output", str(self.repo))
        release.write_bytes(b"replaced")
        os.utime(release, (OLD, OLD))
        self.assertIn("skipped", self.cli("apply", str(row["id"])).stdout)
        self.assertTrue(release.exists())

    def test_nested_trash_edit_and_restored_log_require_new_approval(self):
        trash = self.old_file(self.home / ".local/share/Trash/files/project/sub/report")
        log = self.old_file(self.home / ".claude/debug/old.log")
        rows = self.scan("--only", "agents,trash")
        self.assertEqual({row["kind"] for row in rows}, {"agent-data", "trash"})
        trash.write_bytes(b"replaced")
        os.utime(trash, (OLD, OLD))
        restored = self.old_file(log.with_name("restored.log"))
        result = self.cli("apply", "1", "2")
        self.assertEqual(result.stdout.count("skipped"), 2, result.stdout)
        self.assertTrue(all(p.exists() for p in (trash, log, restored)))
        self.scan("--only", "agents,trash")
        self.assertEqual(self.cli("apply", "1", "2").returncode, 0)
        self.assertFalse(any(p.exists() for p in (trash, log, restored)))

    def test_recommended_cannot_override_picked_ids(self):
        self.old_file(self.dev / "old.zip")
        self.scan("--only", "archives")
        result = self.cli("apply", "--recommended", "1", "--dry-run", check=False)
        self.assertEqual(result.returncode, 2)

    def test_force_is_visible_in_preview(self):
        wt = self.worktree("changes", "draft")
        (wt / "new").touch()
        row = self.find(self.scan(), "worktree", str(wt))
        result = self.cli("apply", "--force", "--dry-run", str(row["id"]))
        self.assertIn("git worktree remove --force", result.stdout)
        self.assertTrue(wt.exists())

    def test_pin_added_during_second_measurement_blocks_removal(self):
        for name in ("a", "b"):
            self.old_file(self.dev / name / "data.zip")
        rows = self.scan("--only", "archives")
        self.assertEqual(len(rows), 2)
        state = self.tmp / "state/agent-cleanup"

        def measure(path):
            if path == rows[1]["path"]:
                (self.dev / "b/.keep").touch()
            return 1

        with patch.dict(os.environ, self.env), patch.object(cleanup, "STATE_DIR", state), \
                patch.object(cleanup, "LOG_FILE", state / "history"), patch.object(cleanup, "du", measure):
            self.assertEqual(cleanup.main(["apply", "--plan", self.plan_id, "1", "2"]), 1)
        self.assertFalse((self.dev / "a/data.zip").exists())
        self.assertTrue((self.dev / "b/data.zip").exists())

    def test_cache_lookup_failure_and_docker_server_switch(self):
        failed = Namespace(returncode=1, stdout="")
        report = Namespace(returncode=0, stdout="Build Cache\t1GB")
        with patch.object(cleanup.run_archive, "tool_path", return_value=str(self.tmp / "tool")), \
                patch.object(cleanup, "run", side_effect=[failed, Namespace(returncode=0, stdout="A"), report,
                                                         Namespace(returncode=0, stdout="B"), report]), \
                patch.object(cleanup, "protected_paths", return_value=set()), \
                patch.object(cleanup, "process_cwds", return_value=[]):
            self.assertFalse(cleanup.cache_items("npm"))
            row, = cleanup.cache_items("docker")
            with self.assertRaises(cleanup.PlanChanged):
                cleanup.execute_measured(row, Namespace(dry_run=True), Namespace())

    def test_cache_command_or_location_must_still_match(self):
        row = cleanup.item("cache", "REMOVE", self.tmp, "test", command=["old"], name="npm")
        other = cleanup.item("cache", "REMOVE", self.home, "test", command=["old"], name="npm")
        with patch.object(cleanup, "cache_items", return_value=[other, dict(row, command=["new"])]), \
                patch.object(cleanup, "protected_paths", return_value=set()):
            self.assertIsNone(cleanup.recheck(row, Namespace()))

    def test_artifacts_reuse_inventory_for_size_and_marker_checks(self):
        modules = self.dev / "site/node_modules"
        self.old_file(modules / "entry")
        for folder in (modules, modules.parent):
            os.utime(folder, (OLD, OLD))
        with patch.object(cleanup, "du", side_effect=AssertionError("second size walk")), \
                patch.object(cleanup, "protected_paths", return_value=set()), \
                patch.object(cleanup, "AGENT_WORKTREE_ROOTS", {}):
            opts = Namespace(root=[str(self.dev)], agent_root=[], repo=[], only=["artifacts"],
                             depth=1, stale_days=0, min_size=0, fetch=False)
            row = self.find(cleanup.scan(opts), "artifacts", str(modules.parent))
            self.assertEqual(row["size"], 8)
            (modules / ".keep").touch()
            for path in (modules / ".keep", modules):
                os.utime(path, (OLD, OLD))
            self.assertFalse(cleanup.scan(opts))
