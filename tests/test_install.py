import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(os.environ, HOME=temp.name, USERPROFILE=temp.name, CODEX_HOME="", COPILOT_HOME="",
                        APPDATA=temp.name, XDG_STATE_HOME=str(self.home / "state"))

    def install(self, *args):
        script = Path(__file__).resolve().parents[1] / "scripts/install_shared.py"
        return subprocess.run([sys.executable, str(script), *args], env=self.env, capture_output=True, check=False)

    def test_single_agent_install_without_other_client(self):
        for agent in ("copilot", "codex", "claude", "agents"):
            with self.subTest(agent=agent):
                home = self.home / agent
                self.env.update(HOME=str(home), USERPROFILE=str(home))
                result = self.install("--agent", agent)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(list(home.iterdir()), [home / ("." + agent)])
                skill = home / ("." + agent) / "skills/cleanup"
                for name in ("SKILL.md", "scripts/agent_cleanup.py", "scripts/run_archive.py"):
                    self.assertTrue((skill / name).is_file())
                self.assertIn(b"0 updated", self.install("--agent", agent).stdout)
                (skill / "SKILL.md").write_text("custom")
                self.assertNotEqual(self.install("--agent", agent).returncode, 0)
                self.assertEqual((skill / "SKILL.md").read_text(), "custom")

    def test_detect_one_then_both(self):
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(list(self.home.iterdir()))
        for agent in ("copilot", "codex"):
            root = self.home / ("." + agent)
            root.mkdir()
            self.assertEqual(self.install().returncode, 0)
            self.assertTrue((root / "skills/cleanup/SKILL.md").exists())

    def test_both_and_custom_homes(self):
        self.env.update(CODEX_HOME=str(self.home / "cx"), COPILOT_HOME=str(self.home / "cp"))
        result = self.install("--agent", "both")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({d.name for d in self.home.iterdir()}, {"cx", "cp"})
        for root in ("cx", "cp"):
            self.assertTrue((self.home / root / "skills/cleanup/SKILL.md").is_file())
        self.assertEqual(self.install("--agent", "both").returncode, 0)

    def test_both_preflights_customizations(self):
        copilot = self.home / ".copilot/skills/cleanup"
        copilot.mkdir(parents=True)
        (copilot / "SKILL.md").write_text("custom")
        self.assertNotEqual(self.install("--agent", "both").returncode, 0)
        self.assertFalse((self.home / ".codex").exists())
        self.assertEqual((copilot / "SKILL.md").read_text(), "custom")
        self.assertNotEqual(self.install("--unlink").returncode, 0)

    @unittest.skipIf(os.name == "nt", "shared symlink is POSIX-only")
    def test_install_update_conflicts_and_rollback(self):
        link = self.home / ".copilot/skills/cleanup"
        source = self.home / ".codex/skills/cleanup/SKILL.md"
        self.assertEqual(self.install("--agent", "both").returncode, 0)
        self.assertTrue((link / "SKILL.md").samefile(source))
        self.assertIn(b"0 updated", self.install().stdout)
        source.write_text("custom")
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(self.install("--unlink").returncode, 0)
        self.assertFalse(link.is_symlink())
        self.assertEqual(source.read_text(), "custom")
        link.mkdir()
        self.assertNotEqual(self.install().returncode, 0)
        self.assertTrue(link.is_dir())
