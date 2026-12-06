"""Exercise Rex delivery outcomes on a disposable private server with cat blocks.

Every mutation targets the isolated server only; the default rex server and
its live sessions are never touched.
"""

import os
import shutil
import time
import unittest

from tests.helpers import FakeEnvironment, run_cli
from test_live_spec import IsolatedRexServer


class RexDeliveryTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("rex"):
            if os.environ.get("E2E_REQUIRE_ALL") == "1":
                self.fail("rex is required")
            self.skipTest("rex is unavailable")
        self.server = self.enterContext(IsolatedRexServer())
        self.server.new_session("safe", "cat")
        self.block = self.server.block_id("safe")
        self.fake = self.enterContext(FakeEnvironment())
        self.env = dict(self.server.env, PATH=f"{self.fake.bin_dir}:{self.server.env['PATH']}")

    def wrapper(self, before="", after=""):
        self.fake.install_script(
            "rex",
            f"""
import subprocess,sys
argv=sys.argv[1:]
rex={shutil.which("rex")!r}
{before}
result=subprocess.run([rex,*argv],capture_output=True)
{after}
sys.stdout.buffer.write(result.stdout)
sys.stderr.buffer.write(result.stderr)
sys.exit(result.returncode)
""",
        )

    def capture(self, block=None):
        return self.server.rex("capture", "-b", block or self.block, "--format", "text", "--trim").stdout

    def send(self, *opts, code=0):
        res = run_cli(["send", *opts, "rex:" + self.block, "--", r"-例\;"], env=self.env)
        self.assertEqual(res.returncode, code, res.stderr)
        return res.stderr

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                self.fail("the target cat block did not reach the expected screen")
            time.sleep(0.05)

    def test_delivery_reaches_only_the_target_block(self):
        self.server.new_session("other", "cat")
        other = self.server.block_id("other")
        self.send("--no-enter")
        self.wait_for(lambda: self.capture().count(r"-例\;") == 1)
        # The second send appends to the same unsubmitted line; Enter submits
        # the joined text and cat echoes it back as a second copy.
        self.send()
        self.wait_for(lambda: self.capture().count(r"-例\;-例\;") == 2)
        self.assertNotIn(r"-例\;", self.capture(other))

    def test_literal_text_without_shell_escaping(self):
        for text in ("a; b", ";", "b\\;", "--flag"):
            res = run_cli(["send", "--no-enter", "rex:" + self.block, "--", text], env=self.env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.wait_for(lambda: text in self.capture())

    def test_lost_reply_after_send(self):
        self.wrapper(after="if argv[1]=='send': sys.exit(1)")
        detail = self.send(code=6)
        self.assertIn("未確認", detail)
        # The text really reached the block even though the reply was lost.
        self.assertIn(r"-例\;", self.capture())

    def test_enter_failure_after_text(self):
        # Fail the Enter call before it reaches the server: the text stays staged.
        self.wrapper(before="if argv[1]=='send-key':\n    print('enter failed', file=sys.stderr); sys.exit(1)")
        detail = self.send(code=6)
        self.assertIn("text sent, Enter failed", detail)
        self.wait_for(lambda: self.capture().count(r"-例\;") == 1)

    def test_dead_block_is_readable_but_not_sendable(self):
        self.server.new_session("e2e-dead", "sh", "-c", "echo DEAD-OUTPUT; exit 0", keep_open=True)
        time.sleep(0.5)
        dead = self.server.block_id("e2e-dead")
        read = run_cli(["read", "--format", "json", "rex:" + dead], env=self.server.env)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertIn("DEAD-OUTPUT", read.stdout)
        sent = run_cli(["send", "rex:" + dead, "hello"], env=self.server.env)
        self.assertEqual(sent.returncode, 4, sent.stderr)
