"""Tests for install.sh and check.sh. Run: python3 -m unittest test_install.py

Each case runs the scripts with HOME in a temp folder and no herdr on PATH, so nothing touches the
real links and the plugin steps are skipped.
"""
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LINKS = {
    ".local/bin/boxstep": "core/boxstep.py",
    ".local/bin/herdr-inbox-ingest": "core/ingest.py",
    ".local/bin/herdr-agent-focus.sh": "adapters/herdr/agent-focus.sh",
    ".claude/hooks/herdr-answers-guard.py": "adapters/claude-code/herdr-answers-guard.py",
}


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, name, *args):
        env = {"HOME": self.home, "PATH": "/usr/bin:/bin"}
        return subprocess.run(["bash", os.path.join(HERE, name), *args], capture_output=True, text=True, env=env)

    def dest(self, rel):
        return os.path.join(self.home, rel)

    def old_checkout(self):
        """A folder standing in for a checkout the files used to live in, with every dest linked into it."""
        old = os.path.join(self.home, "old")
        for rel in LINKS:
            src = os.path.join(old, os.path.basename(rel))
            os.makedirs(os.path.dirname(src), exist_ok=True)
            open(src, "w").close()
            os.makedirs(os.path.dirname(self.dest(rel)), exist_ok=True)
            os.symlink(src, self.dest(rel))
        return old

    def test_fresh_home_gets_every_link_and_check_passes(self):
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        for rel, src in LINKS.items():
            self.assertEqual(os.readlink(self.dest(rel)), os.path.join(HERE, src))
        self.assertIn("skipped", res.stdout)
        check = self.run_script("check.sh")
        for label in ("boxstep", "herdr-inbox-ingest", "herdr-agent-focus.sh", "answers guard"):
            self.assertIn("PASS  %s linked" % label, check.stdout)
        self.assertIn("SKIP  herdr plugins", check.stdout)

    def test_rerun_changes_nothing(self):
        self.run_script("install.sh")
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.count("ok "), len(LINKS))
        self.assertNotIn("linked ", res.stdout)

    def test_a_link_elsewhere_is_left_alone(self):
        old = self.old_checkout()
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.count("own "), len(LINKS))
        for rel in LINKS:
            self.assertTrue(os.readlink(self.dest(rel)).startswith(old + "/"))
        check = self.run_script("check.sh")
        self.assertEqual(check.returncode, 1)
        for label in ("herdr-inbox-ingest", "herdr-agent-focus.sh", "answers guard"):
            self.assertIn("FAIL  %s: " % label, check.stdout)

    def test_replace_from_takes_over_links_into_that_folder_only(self):
        old = self.old_checkout()
        mine = os.path.join(self.home, "mine", "ingest")
        os.makedirs(os.path.dirname(mine))
        open(mine, "w").close()
        os.remove(self.dest(".local/bin/herdr-inbox-ingest"))
        os.symlink(mine, self.dest(".local/bin/herdr-inbox-ingest"))
        res = self.run_script("install.sh", "--replace-from", old + "/")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(self.dest(".local/bin/herdr-inbox-ingest")), mine)
        for rel in (".local/bin/herdr-agent-focus.sh", ".claude/hooks/herdr-answers-guard.py"):
            self.assertEqual(os.readlink(self.dest(rel)), os.path.join(HERE, LINKS[rel]))

    def test_a_real_file_is_left_alone(self):
        dest = self.dest(".claude/hooks/herdr-answers-guard.py")
        os.makedirs(os.path.dirname(dest))
        with open(dest, "w") as f:
            f.write("mine\n")
        res = self.run_script("install.sh", "--replace-from", self.home)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.islink(dest))
        with open(dest) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_bad_arguments_are_refused_before_anything_is_linked(self):
        self.assertEqual(self.run_script("install.sh", "--force").returncode, 2)
        self.assertEqual(self.run_script("install.sh", "--replace-from").returncode, 2)
        self.assertFalse(os.path.exists(self.dest(".local/bin/herdr-inbox-ingest")))


if __name__ == "__main__":
    unittest.main()
