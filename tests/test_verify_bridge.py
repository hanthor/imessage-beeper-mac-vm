"""scripts/beeper/verify-bridge.sh: kickstart, poll the guest log, report.

ssh and sleep are replaced by stubs on PATH, so the script runs for real
without a VM or a ten second wait between polls. The ssh stub records every
call and answers each log-tail poll from a numbered fixture file.
"""
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "beeper", "verify-bridge.sh")

SSH_STUB = """#!/bin/sh
for a; do last="$a"; done
printf '%s\\n' "$*" >> "$STUB_DIR/ssh.log"
case "$last" in
  *"tail -n 8"*)
    n=$(cat "$STUB_DIR/count" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$STUB_DIR/count"
    [ -f "$STUB_DIR/poll-$n" ] && cat "$STUB_DIR/poll-$n"
    ;;
esac
exit 0
"""
SLEEP_STUB = "#!/bin/sh\nexit 0\n"


class VerifyBridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.bin = os.path.join(self.dir, "bin")
        os.mkdir(self.bin)
        for name, body in (("ssh", SSH_STUB), ("sleep", SLEEP_STUB)):
            path = os.path.join(self.bin, name)
            with open(path, "w") as fh:
                fh.write(body)
            os.chmod(path, 0o755)

    def poll(self, n, content):
        with open(os.path.join(self.dir, "poll-%d" % n), "wb") as fh:
            fh.write(content)

    def run_script(self, **env):
        full = {k: v for k, v in os.environ.items()
                if k not in ("KVM", "KCTX", "KNS")}
        full["PATH"] = self.bin + os.pathsep + full["PATH"]
        full["STUB_DIR"] = self.dir
        full.update(env)
        return subprocess.run(["bash", SCRIPT], env=full,
                              capture_output=True, text=True, timeout=60)

    def ssh_calls(self):
        with open(os.path.join(self.dir, "ssh.log")) as fh:
            return fh.read().splitlines()

    def test_connected_on_first_poll(self):
        self.poll(1, b"2024 INF Connected to iMessage\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("kickstarted; polling log for 3 minutes...", res.stdout)
        self.assertIn("--- poll 1:", res.stdout)
        self.assertIn("BRIDGE CONNECTED", res.stdout)
        self.assertEqual(len(self.ssh_calls()), 2)  # kickstart + one poll

    def test_kickstart_runs_before_polling(self):
        self.poll(1, b"Connected\n")
        self.run_script()
        first = self.ssh_calls()[0]
        self.assertTrue(first.endswith(
            "/bin/launchctl kickstart -k gui/501/io.github.tuna-os.corral.imessage"))

    def test_keeps_polling_until_connected(self):
        self.poll(1, b"you're not logged into iMessage\n")
        self.poll(2, b"")
        self.poll(3, b"Connected\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--- poll 3:", res.stdout)
        self.assertNotIn("--- poll 4:", res.stdout)
        self.assertEqual(len(self.ssh_calls()), 4)  # kickstart + 3 polls

    def test_never_connected_exits_one_after_eighteen_polls(self):
        self.poll(1, b"you're not logged into iMessage\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("BRIDGE CONNECTED", res.stdout)
        self.assertIn("--- poll 18:", res.stdout)
        self.assertNotIn("--- poll 19:", res.stdout)
        self.assertIn("NOT CONNECTED within window", res.stderr)
        self.assertEqual(len(self.ssh_calls()), 19)  # kickstart + 18 polls

    def test_log_tail_is_filtered_to_known_markers(self):
        self.poll(1, b"INF routine noise\n"
                     b"FTL could not start\n"
                     b"DBG more noise\n"
                     b"operation not permitted\n")
        res = self.run_script()
        self.assertIn("FTL could not start", res.stdout)
        self.assertIn("operation not permitted", res.stdout)
        self.assertNotIn("routine noise", res.stdout)
        self.assertNotIn("more noise", res.stdout)

    def test_only_the_last_three_matching_lines_are_shown(self):
        self.poll(1, b"".join(b"FTL failure %d\n" % i for i in range(1, 6)))
        res = self.run_script()
        poll = res.stdout.split("--- poll 1:")[1].split("--- poll 2:")[0]
        self.assertNotIn("failure 2", poll)
        for i in (3, 4, 5):
            self.assertIn("failure %d" % i, poll)

    def test_nul_bytes_in_the_log_do_not_hide_the_connected_line(self):
        self.poll(1, b"C\x00o\x00n\x00n\x00e\x00c\x00t\x00e\x00d\x00\n")
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("BRIDGE CONNECTED", res.stdout)

    def test_defaults_target_the_messages_vm(self):
        self.poll(1, b"Connected\n")
        self.run_script()
        call = self.ssh_calls()[0]
        self.assertIn("virtctl --context karnataka-k3s -n corral-vms "
                      "port-forward --stdio=true vmi/messages 22", call)
        self.assertIn("messages-ssh/id_ed25519", call)

    def test_kvm_context_and_namespace_overrides_reach_ssh(self):
        self.poll(1, b"Connected\n")
        self.run_script(KVM="bridge2", KCTX="other-ctx", KNS="other-ns")
        call = self.ssh_calls()[0]
        self.assertIn("virtctl --context other-ctx -n other-ns "
                      "port-forward --stdio=true vmi/bridge2 22", call)
        self.assertIn("bridge2-ssh/id_ed25519", call)


if __name__ == "__main__":
    unittest.main()
