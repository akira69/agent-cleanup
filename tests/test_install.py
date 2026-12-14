import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipIf(os.name == "nt", "shared installer is POSIX-only")
class InstallTest(unittest.TestCase):
    def test_install_update_conflicts_and_rollback(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, CODEX_HOME="")
            script = Path(__file__).resolve().parents[1] / "scripts/install_shared.py"

            def install(*args):
                return subprocess.run([sys.executable, str(script), *args], env=env, capture_output=True, check=False)

            link = Path(home) / ".copilot/skills/cleanup"
            source = Path(home) / ".codex/skills/cleanup/SKILL.md"
            self.assertEqual(install().returncode, 0)
            self.assertTrue((link / "SKILL.md").samefile(source))
            self.assertIn(b"0 updated", install().stdout)
            source.write_text("custom")
            self.assertNotEqual(install().returncode, 0)
            self.assertEqual(install("--unlink").returncode, 0)
            self.assertFalse(link.is_symlink())
            self.assertEqual(source.read_text(), "custom")
            link.mkdir()
            self.assertNotEqual(install().returncode, 0)
            self.assertTrue(link.is_dir())
