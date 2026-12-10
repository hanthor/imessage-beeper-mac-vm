"""scripts/beeper/messages-signin.sh: the sign-in flow after the preflight.

The console driver, corral, tesseract, ssh and sleep are stubs on PATH, so the
script runs for real without a VM. The driver stub logs every call and fails
`wait` for each pattern listed in fail-wait; the ssh stub answers the final
MobileMeAccounts read from accounts.out. Covered here: the 2FA code
sanitising and length check, the OCR readback of the typed email, the optional
Mac-password prompt and the signed-in verdict.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "beeper", "messages-signin.sh")

DRIVER_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_DIR/driver.log"
case "$1" in
  wait)
    [ -f "$STUB_DIR/fail-wait" ] && grep -qxF -- "$2" "$STUB_DIR/fail-wait" \\
      && exit 1
    ;;
  ocr)
    [ -f "$STUB_DIR/ocr.out" ] && cat "$STUB_DIR/ocr.out"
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
case "$last" in
  *MobileMeAccounts*) [ -f "$STUB_DIR/accounts.out" ] && cat "$STUB_DIR/accounts.out" ;;
esac
exit 0
"""
NOOP_STUB = "#!/bin/sh\nexit 0\n"
WAIT_2FA = "Verification Code"
WAIT_MAC = "Enter Mac Password"


class MessagesSigninTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.bin = os.path.join(self.dir, "bin")
        os.mkdir(self.bin)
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
        # Defaults for a clean run: the 2FA and Mac-password prompts do not
        # appear, the email is echoed back, and the guest has one account.
        self.fail_wait([WAIT_2FA, WAIT_MAC])
        self.write("ocr.out", "trogdor3000 typed\n")
        self.write("accounts.out", "1\n")

    def write(self, name, content):
        with open(os.path.join(self.dir, name), "w") as fh:
            fh.write(content)

    def fail_wait(self, patterns):
        self.write("fail-wait", "".join(p + "\n" for p in patterns))

    def run_script(self, stdin="", **env):
        full = {k: v for k, v in os.environ.items()
                if k not in ("KVM", "KCTX", "KNS", "APPLE_EMAIL")}
        full.update(PATH=self.bin + os.pathsep + full["PATH"],
                    HOME=self.dir, TMPDIR=self.dir, STUB_DIR=self.dir,
                    CORRAL_CONSOLE=self.driver, BW_SESSION="token")
        full.update(env)
        return subprocess.run([shutil.which("bash"), SCRIPT], env=full,
                              input=stdin, capture_output=True, text=True,
                              timeout=60)

    def log(self, name):
        path = os.path.join(self.dir, name)
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            return fh.read().splitlines()

    def test_signed_in_without_two_factor(self):
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SIGNED IN: MobileMeAccounts has account(s)", res.stdout)
        self.assertNotIn("Paste ONE", res.stdout)
        # Only the Apple ID password is vault-typed.
        corral = self.log("corral.log")
        self.assertEqual(len(corral), 1, corral)
        self.assertIn("--item James Apple ID --field password", corral[0])

    def test_default_and_override_email_are_typed(self):
        self.run_script()
        self.assertIn("type trogdor3000@gmail.com", self.log("driver.log"))
        self.write("ocr.out", "someone typed\n")
        self.run_script(APPLE_EMAIL="someone@example.org",
                        APPLE_ITEM="Other Apple ID")
        self.assertIn("type someone@example.org", self.log("driver.log"))
        self.assertIn("--item Other Apple ID --field password",
                      self.log("corral.log")[-1])

    def test_two_factor_code_is_typed(self):
        self.fail_wait([WAIT_MAC])
        res = self.run_script(stdin="123456\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Paste ONE", res.stdout)
        driver = self.log("driver.log")
        at = driver.index("type 123456")
        self.assertEqual(driver[at + 1], "key RET")

    def test_two_factor_code_is_stripped_to_digits(self):
        self.fail_wait([WAIT_MAC])
        res = self.run_script(stdin=" 12 34-56 \n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("type 123456", self.log("driver.log"))

    def test_short_or_long_two_factor_code_is_refused(self):
        self.fail_wait([WAIT_MAC])
        for code in ("12345", "1234567", "abcdef", ""):
            with self.subTest(code=code):
                res = self.run_script(stdin=code + "\n")
                self.assertEqual(res.returncode, 1)
                self.assertIn("not a 6-digit code", res.stderr)
                self.assertNotIn("SIGNED IN", res.stdout)
                typed = [c for c in self.log("driver.log")
                         if c.startswith("type ") and c[5:].isdigit()]
                self.assertEqual(typed, [], "a bad code reached the guest")

    def test_mac_password_prompt_is_answered(self):
        self.fail_wait([WAIT_2FA])
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        corral = self.log("corral.log")
        self.assertEqual(len(corral), 2, corral)
        self.assertIn("--item macos-beeper VM --field password", corral[1])

    def test_not_signed_in_when_guest_has_no_account(self):
        for out in ("0\n", ""):
            with self.subTest(accounts=out):
                self.write("accounts.out", out)
                res = self.run_script()
                self.assertEqual(res.returncode, 1)
                self.assertIn("NOT SIGNED IN", res.stderr)
                self.assertNotIn("SIGNED IN:", res.stdout)

    def test_email_not_echoed_stops_before_submitting(self):
        self.write("ocr.out", "something else\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 1)
        self.assertIn("email not echoed", res.stderr)
        self.assertEqual(self.log("corral.log"), [],
                         "the password was typed after a failed readback")
        self.assertNotIn("key RET", self.log("driver.log"))

    def test_settings_not_ready_stops_before_any_input(self):
        self.fail_wait(["Sign in with your Apple Account"])
        res = self.run_script()
        self.assertEqual(res.returncode, 1)
        self.assertIn("settings not ready", res.stderr)
        self.assertEqual(
            [c for c in self.log("driver.log") if not c.startswith("wait")],
            [])

    def test_vault_failure_aborts(self):
        res = self.run_script(CORRAL_RC="3")
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("SIGNED IN", res.stdout)


if __name__ == "__main__":
    unittest.main()
