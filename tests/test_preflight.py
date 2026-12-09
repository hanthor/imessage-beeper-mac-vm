"""scripts/beeper/{fda-grant,messages-signin}.sh: preflight guards.

Both scripts drive a macOS guest through corral, tesseract and the console
driver. Each must refuse to start, before touching the guest, when a required
tool or BW_SESSION is missing, and must remove its per-run scratch dir on the
way out. PATH holds only stubs plus symlinks to mktemp and rm, so the result
does not depend on what the host has installed.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = ("fda-grant.sh", "messages-signin.sh")
STUB = '#!/bin/sh\necho "$0 $*" >> "$STUB_DIR/calls.log"\nexit 0\n'


class PreflightTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.bin = os.path.join(self.dir, "bin")
        self.scratch = os.path.join(self.dir, "tmp")
        os.mkdir(self.bin)
        os.mkdir(self.scratch)
        for tool in ("mktemp", "rm"):
            os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        self.driver = os.path.join(self.dir, "driver.py")
        self.add_stub(self.driver)

    def add_stub(self, path):
        with open(path, "w") as fh:
            fh.write(STUB)
        os.chmod(path, 0o755)

    def run_script(self, name, bw_session=True):
        env = {
            "PATH": self.bin,
            "HOME": self.dir,
            "TMPDIR": self.scratch,
            "STUB_DIR": self.dir,
            "CORRAL_CONSOLE": self.driver,
        }
        if bw_session:
            env["BW_SESSION"] = "token"
        script = os.path.join(ROOT, "scripts", "beeper", name)
        return subprocess.run([shutil.which("bash"), script], env=env,
                              capture_output=True, text=True, timeout=60)

    def assert_refused(self, res, message):
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn(message, res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "calls.log")),
                         "a tool ran before the preflight finished")
        self.assertEqual(os.listdir(self.scratch), [],
                         "scratch dir left behind")

    def test_missing_corral(self):
        self.add_stub(os.path.join(self.bin, "tesseract"))
        for name in SCRIPTS:
            with self.subTest(script=name):
                self.assert_refused(self.run_script(name), "missing: corral")

    def test_missing_tesseract(self):
        self.add_stub(os.path.join(self.bin, "corral"))
        for name in SCRIPTS:
            with self.subTest(script=name):
                self.assert_refused(self.run_script(name),
                                    "missing: tesseract")

    def test_missing_driver(self):
        self.add_stub(os.path.join(self.bin, "corral"))
        self.add_stub(os.path.join(self.bin, "tesseract"))
        os.remove(self.driver)
        for name in SCRIPTS:
            with self.subTest(script=name):
                self.assert_refused(self.run_script(name),
                                    "missing: " + self.driver)

    def test_missing_bw_session(self):
        self.add_stub(os.path.join(self.bin, "corral"))
        self.add_stub(os.path.join(self.bin, "tesseract"))
        for name in SCRIPTS:
            with self.subTest(script=name):
                res = self.run_script(name, bw_session=False)
                self.assert_refused(res, "export BW_SESSION first")


if __name__ == "__main__":
    unittest.main()
