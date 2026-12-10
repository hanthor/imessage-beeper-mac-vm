"""scripts/beeper/fda-grant.sh: the Full Disk Access flow after the preflight.

The console driver, corral, ssh and sleep are stubs, so the script runs for
real without a VM. The driver stub logs every call, fails `wait` for each
pattern listed in fail-wait and answers the n-th `ocr` call from ocr-<n>
(the script OCRs the FDA list for bbctl, the auth sheet after the toggle,
then the FDA list again for mautrix). The row lookup that the script does in
an inline python3 snippet imports `driver` from $HOME/dev/corral, which this
test points at a fake module that answers from row.out.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "beeper", "fda-grant.sh")

DRIVER_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_DIR/driver.log"
case "$1" in
  wait)
    [ -f "$STUB_DIR/fail-wait" ] && grep -qxF -- "$2" "$STUB_DIR/fail-wait" \\
      && exit 1
    ;;
  ocr)
    n=$(cat "$STUB_DIR/ocr-count" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$STUB_DIR/ocr-count"
    [ -f "$STUB_DIR/ocr-$n" ] && cat "$STUB_DIR/ocr-$n"
    ;;
esac
exit 0
"""
CORRAL_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_DIR/corral.log"
exit "${CORRAL_RC:-0}"
"""
SSH_STUB = """#!/bin/sh
for a; do last="$a"; done
printf '%s\\n' "$*" >> "$STUB_DIR/ssh.log"
exit 0
"""
NOOP_STUB = "#!/bin/sh\nexit 0\n"
FAKE_DRIVER_MODULE = """import os


def find_text(path, text):
    row = os.path.join(os.environ["STUB_DIR"], "row.out")
    if not os.path.exists(row):
        return None
    with open(row) as fh:
        parts = fh.read().split()
    return (int(parts[0]), int(parts[1])) if parts else None
"""
BBCTL_PATH = ("/Users/beeper/Library/Application Support/corral-macos/bin/"
              "bbctl")
MATRIX_PATH = ("/Users/beeper/Library/Application Support/corral-macos/"
               "bbctl/data/binaries/mautrix-imessage")


class FdaGrantTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.bin = os.path.join(self.dir, "bin")
        self.scratch = os.path.join(self.dir, "tmp")
        os.mkdir(self.bin)
        os.mkdir(self.scratch)
        self.driver = os.path.join(self.dir, "driver.py")
        for path, body in (
            (self.driver, DRIVER_STUB),
            (os.path.join(self.bin, "corral"), CORRAL_STUB),
            (os.path.join(self.bin, "ssh"), SSH_STUB),
            (os.path.join(self.bin, "tesseract"), NOOP_STUB),
            (os.path.join(self.bin, "sleep"), NOOP_STUB),
        ):
            with open(path, "w") as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        mod = os.path.join(self.dir, "dev", "corral", "scripts",
                           "macos-console")
        os.makedirs(mod)
        with open(os.path.join(mod, "driver.py"), "w") as fh:
            fh.write(FAKE_DRIVER_MODULE)
        # A clean run: both binaries are already listed, the bbctl row is at
        # (111, 222) and no password sheet appears after the toggle.
        self.ocr("bbctl\n", "no sheet\n", "bbctl mautrix-imessage\n")
        self.write("row.out", "111 222\n")

    def write(self, name, content):
        with open(os.path.join(self.dir, name), "w") as fh:
            fh.write(content)

    def ocr(self, *outputs):
        for n, text in enumerate(outputs, 1):
            self.write("ocr-%d" % n, text)

    def fail_wait(self, *patterns):
        self.write("fail-wait", "".join(p + "\n" for p in patterns))

    def run_script(self, **env):
        full = {
            "PATH": self.bin + os.pathsep + os.path.dirname(
                shutil.which("python3")) + os.pathsep + "/usr/bin:/bin",
            "HOME": self.dir,
            "TMPDIR": self.scratch,
            "STUB_DIR": self.dir,
            "CORRAL_CONSOLE": self.driver,
            "BW_SESSION": "token",
        }
        full.update(env)
        return subprocess.run([shutil.which("bash"), SCRIPT], env=full,
                              capture_output=True, text=True, timeout=60)

    def log(self, name):
        try:
            with open(os.path.join(self.dir, name)) as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []

    def test_everything_already_listed_adds_nothing(self):
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("FDA pass done", res.stdout)
        driver = self.log("driver.log")
        self.assertNotIn("press 521 288 1 0.5", driver, "picker was opened")
        self.assertEqual(self.log("corral.log"), [], "no auth was needed")
        # The bbctl row is selected then flipped with Space.
        self.assertIn("press 111 222 1 0.5", driver)
        self.assertEqual(driver[driver.index("press 111 222 1 0.5") + 1],
                         "key SPC")
        self.assertEqual(os.listdir(self.scratch), [],
                         "scratch dir left behind")

    def test_guest_is_prepared_before_settings_opens(self):
        self.run_script()
        ssh = self.log("ssh.log")
        self.assertIn("AppleKeyboardUIMode -int 3", ssh[0])
        self.assertIn("open -a \"System Settings\"", ssh[1])
        for line in ssh:
            self.assertIn("-l beeper corral-macos", line)
            self.assertIn("vmi/messages 22", line)
            self.assertIn("--context karnataka-k3s -n corral-vms", line)
            self.assertIn("/messages-ssh/id_ed25519", line)

    def test_kvm_context_and_namespace_overrides_are_used(self):
        self.ocr("no list\n", "no sheet\n", "mautrix\n")
        res = self.run_script(KVM="vm2", KCTX="ctx2", KNS="ns2")
        self.assertEqual(res.returncode, 0, res.stderr)
        for line in self.log("ssh.log"):
            self.assertIn("--context ctx2 -n ns2", line)
            self.assertIn("vmi/vm2 22", line)
            self.assertIn("/vm2-ssh/id_ed25519", line)
        self.assertEqual(
            self.log("corral.log"),
            ["macos apple-field vm2 --context ctx2 -n ns2 "
             "--item macos-beeper VM --field password "
             "--confirm-focused-field --confirm-us-layout --enter"])

    def test_missing_bbctl_is_added_through_go_to_folder(self):
        self.ocr("nothing listed\n", "no sheet\n", "mautrix\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        driver = self.log("driver.log")
        start = driver.index("press 521 288 1 0.5")
        self.assertEqual(
            driver[start:start + 4],
            ["press 521 288 1 0.5", "key /",
             "type " + BBCTL_PATH.lstrip("/"), "key RET"])
        # Go-to-Folder is confirmed with a second Return, then the vault
        # password goes in once.
        self.assertEqual(driver[start + 4], "key RET")
        self.assertEqual(len(self.log("corral.log")), 1)

    def test_password_sheet_after_toggle_triggers_auth(self):
        self.ocr("bbctl\n", "Enter your password to allow this\n",
                 "mautrix\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.log("corral.log")), 1)

    def test_password_sheet_match_is_case_insensitive(self):
        self.ocr("BBCTL\n", "ENTER YOUR PASSWORD\n", "MAUTRIX\n")
        self.run_script()
        self.assertEqual(len(self.log("corral.log")), 1)

    def test_missing_mautrix_is_added(self):
        self.ocr("bbctl\n", "no sheet\n", "only bbctl here\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        driver = self.log("driver.log")
        self.assertIn("type " + MATRIX_PATH.lstrip("/"), driver)
        self.assertNotIn("type " + BBCTL_PATH.lstrip("/"), driver)
        self.assertEqual(len(self.log("corral.log")), 1)

    def test_both_missing_authenticates_for_each_add(self):
        self.ocr("empty\n", "no sheet\n", "empty\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        driver = self.log("driver.log")
        typed = [c for c in driver if c.startswith("type Users/")]
        self.assertEqual(typed, ["type " + BBCTL_PATH.lstrip("/"),
                                 "type " + MATRIX_PATH.lstrip("/")])
        self.assertEqual(len(self.log("corral.log")), 2)

    def test_bbctl_row_not_found_stops_before_toggling(self):
        os.remove(os.path.join(self.dir, "row.out"))
        res = self.run_script()
        self.assertEqual(res.returncode, 1)
        self.assertIn("bbctl row not found", res.stderr)
        self.assertNotIn("key SPC", self.log("driver.log"))
        self.assertEqual(os.listdir(self.scratch), [],
                         "scratch dir left behind")

    def test_failed_auth_aborts_the_run(self):
        self.ocr("empty\n", "no sheet\n", "mautrix\n")
        res = self.run_script(CORRAL_RC="1")
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("FDA pass done", res.stdout)
        self.assertEqual(len(self.log("corral.log")), 1)
        self.assertNotIn("key SPC", self.log("driver.log"))

    def test_each_wait_failure_reports_its_stage(self):
        stages = (
            ("Privacy", "settings not ready"),
            ("Privacy & Security", "no privacy row"),
            ("Full Disk Access", "no FDA pane"),
            ("Allow the applications", "no FDA list"),
        )
        for pattern, message in stages:
            with self.subTest(pattern=pattern):
                self.fail_wait(pattern)
                res = self.run_script()
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertIn(message, res.stderr)
                self.assertNotIn("FDA pass done", res.stdout)
                self.assertNotIn("key SPC", self.log("driver.log"))
                self.assertEqual(os.listdir(self.scratch), [])
                for name in ("driver.log", "ssh.log"):
                    os.remove(os.path.join(self.dir, name))


if __name__ == "__main__":
    unittest.main()
