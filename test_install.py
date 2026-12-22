"""Tests for install.sh and check.sh. Run: python3 -m unittest test_install.py

Each case runs the scripts from a copy of this checkout, with HOME in a temp folder and neither
herdr nor zig on PATH, so nothing touches the real links or a running host, and the plugin and
build steps are skipped. The cases about the host put a stand-in for zig on PATH.
"""
import os
import shutil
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
HOST_LINK = ".local/bin/boxstep-host"
HOST_BIN = "host/zig-out/bin/boxstep-host"

# Stands in for `zig build`: makes a boxstep-host that writes down how it was called.
ZIG = """#!/bin/sh
[ "$*" = build ] && [ -f build.zig ] || { echo "not a build in host/" >&2; exit 9; }
[ -z "$ZIG_FAILS" ] || { echo "error: no" >&2; exit 1; }
mkdir -p zig-out/bin
cat > zig-out/bin/boxstep-host <<'END'
#!/bin/sh
[ "$1" = version ] && { echo 9.9.9; exit 0; }
echo "$*" >> "$HOME/calls"
[ -z "$HOST_SAYS" ] || { echo "boxstep-host: $HOST_SAYS" >&2; exit 1; }
echo '{"upgraded": true, "version": "9.9.9"}'
END
chmod +x zig-out/bin/boxstep-host
"""


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = os.path.realpath(self.tmp.name)
        self.home, self.repo = os.path.join(top, "home"), os.path.join(top, "repo")
        os.mkdir(self.home)
        shutil.copytree(HERE, self.repo, ignore=shutil.ignore_patterns(".*", "zig-out", "__pycache__", "docs"))
        self.path = "/usr/bin:/bin"

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, name, *args, **env):
        env = {"HOME": self.home, "PATH": self.path, **env}
        return subprocess.run(["bash", os.path.join(self.repo, name), *args], capture_output=True, text=True, env=env)

    def with_zig(self):
        tools = os.path.join(self.home, "tools")
        os.mkdir(tools)
        with open(os.path.join(tools, "zig"), "w") as f:
            f.write(ZIG)
        os.chmod(os.path.join(tools, "zig"), 0o755)
        self.path = tools + ":/usr/bin:/bin"

    def host_calls(self):
        try:
            with open(os.path.join(self.home, "calls")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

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
            self.assertEqual(os.readlink(self.dest(rel)), os.path.join(self.repo, src))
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
            self.assertEqual(os.readlink(self.dest(rel)), os.path.join(self.repo, LINKS[rel]))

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

    def test_without_zig_the_host_is_skipped_and_nothing_fails(self):
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("zig not found, so boxstep-host isn't built or linked", res.stdout)
        self.assertFalse(os.path.lexists(self.dest(HOST_LINK)))
        self.assertIn("SKIP  boxstep-host: ", self.run_script("check.sh").stdout)

    def test_the_host_is_built_linked_and_a_running_one_upgraded(self):
        self.with_zig()
        self.assertIn("FAIL  boxstep-host: not built", self.run_script("check.sh").stdout)
        for said in ("linked ", "ok "):  # and again, as after a pull
            res = self.run_script("install.sh")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertRegex(res.stdout, "(?m)^%s +%s" % (said.strip(), self.dest(HOST_LINK)))
            self.assertIn("the running host is now 9.9.9, with its terminals kept", res.stdout)
        self.assertEqual(os.readlink(self.dest(HOST_LINK)), os.path.join(self.repo, HOST_BIN))
        self.assertEqual(self.host_calls(), ["ctl upgrade"] * 2)
        self.assertIn("PASS  boxstep-host linked", self.run_script("check.sh").stdout)

    def test_no_running_host_is_not_a_failure(self):
        self.with_zig()
        res = self.run_script("install.sh", HOST_SAYS="no host is running")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("none to upgrade", res.stdout)

    def test_an_upgrade_the_host_refuses_is_an_error_in_its_words(self):
        self.with_zig()
        res = self.run_script("install.sh", HOST_SAYS="could not read what this host wrote")
        self.assertEqual(res.returncode, 1)
        self.assertIn("still the old one: could not read what this host wrote", res.stderr)

    def test_a_build_that_fails_leaves_the_host_as_it_was_and_the_rest_installed(self):
        self.with_zig()
        self.run_script("install.sh")
        res = self.run_script("install.sh", ZIG_FAILS="1")
        self.assertEqual(res.returncode, 1)
        self.assertIn("boxstep-host did not build", res.stderr)
        self.assertEqual(self.host_calls(), ["ctl upgrade"])  # the first run's
        self.assertEqual(os.readlink(self.dest(HOST_LINK)), os.path.join(self.repo, HOST_BIN))
        self.assertTrue(os.path.islink(self.dest(".local/bin/boxstep")))

    def test_a_host_linked_from_another_checkout_is_neither_relinked_nor_upgraded(self):
        self.with_zig()
        other = os.path.join(self.home, "other", "boxstep-host")
        os.makedirs(os.path.dirname(other))
        open(other, "w").close()
        os.makedirs(os.path.dirname(self.dest(HOST_LINK)))
        os.symlink(other, self.dest(HOST_LINK))
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.readlink(self.dest(HOST_LINK)), other)
        self.assertEqual(self.host_calls(), [])

    def test_without_zig_a_host_built_here_before_is_linked(self):
        self.with_zig()
        self.run_script("install.sh")
        os.remove(self.dest(HOST_LINK))
        self.path = "/usr/bin:/bin"
        res = self.run_script("install.sh")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("the one built here before", res.stdout)
        self.assertEqual(os.readlink(self.dest(HOST_LINK)), os.path.join(self.repo, HOST_BIN))


if __name__ == "__main__":
    unittest.main()
