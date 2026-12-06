import json

from tests.cli_cases import CliCase
from tests.helpers import (
    LIST_SCHEMA_KEYS,
    rex_block,
    rex_block_id,
    rex_process,
    rex_session,
    sample_herdr_snapshot,
)


class DeliveryTests(CliCase):
    def test_explicit_orca_only_checks_bots(self):
        self.fake.install_rex_stub()
        self.fake.install_herdr_stub()
        self.fake.install_orca_shim(self.fake.make_orca_script_body())
        self.cli("send", "--dry-run", "orca:missing", "hi", code=4)
        self.assertEqual(self.fake.rex_calls() + self.fake.herdr_calls(), [])
        self.assertEqual(self.fake.orca_calls(), [["bot", "list", "--json"]])

    def test_reject_before_lookup(self):
        self.fake.install_rex_stub()
        for msg in (
            "",
            " ",
            "a\tb",
            "a\nb",
            "a\rb",
            "a\x1b",
            "a\x7f",
            "a\x85",
            "a\u2028",
            "あ" * 4097,
        ):
            self.cli("send", "rex:demo", msg, code=2)
        self.assertEqual(self.fake.rex_calls(), [])

    def test_pane_receipt_and_payload(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "cat")])],
            process={rex_block_id(1): rex_process("cat")},
            echo=[rex_block_id(1)],
        )
        (row,) = self.rows("list", "--source", "rex")
        self.assertEqual(set(row), LIST_SCHEMA_KEYS)
        preview = self.rows("send", "--dry-run", "rex:demo", "a b", " c ")
        self.assertEqual(
            preview, dict(sent=False, dry_run=True, enter=True, target=row, message="a b  c ")
        )
        self.assertTrue(all(call[1] != "send" for call in self.fake.rex_calls()))
        for text in ("Enter; echo $HOME", "a;", ";", "b\\;", "a ; b", "--flag"):
            result = self.cli("send", "--format", "json", "--no-enter", "rex:" + rex_block_id(1), "--", text)
            self.assertEqual(
                json.loads(result.stdout),
                dict(sent=True, dry_run=False, enter=False, target=row, message=text),
            )
            cmd = [c for c in self.fake.rex_calls() if c[1] == "send"][-1]
            # Rex receives the exact text after a -- separator; nothing is escaped.
            self.assertEqual(cmd, ["--autostart=false", "send", "-s", "session:s1", "-b", rex_block_id(1), "--", text])
        self.cli("send", "rex:" + rex_block_id(1), "--", "-abc")
        text, enter = [c for c in self.fake.rex_calls() if c[1] in ("send", "send-key")][-2:]
        self.assertEqual(text, ["--autostart=false", "send", "-s", "session:s1", "-b", rex_block_id(1), "--", "-abc"])
        self.assertEqual(enter, ["--autostart=false", "send-key", "-s", "session:s1", "-b", rex_block_id(1), "enter"])

    def test_herdr_delivery_stages(self):
        tool = self.fake.install_herdr_stub(snapshot=sample_herdr_snapshot())
        log = self.intercept(tool, "")
        for text in (
            "--help",
            "-hello",
            "--",
            "--session=test",
            "--remote",
            "--remote-keybindings=local",
        ):
            start = len(self.calls(log))
            self.cli("send", "--no-enter", "herdr:w1:p1", "--", text)
            calls = [c for c in self.calls(log)[start:] if c[:2] == ["pane", "send-text"]]
            self.assertEqual("".join(c[3] for c in calls), text)
            self.assertTrue(all(c[:3] == ["pane", "send-text", "w1:p1"] for c in calls))
            if text.startswith(("--session", "--remote")):
                self.assertEqual(calls[0][-1], "-")
        self.cli("send", "herdr:my-app/1", "hello", "world")
        self.assertEqual(
            [c for c in self.calls(log) if c[:2] in (["pane", "send-text"], ["pane", "send-keys"])][-2:],
            [
                ["pane", "send-text", "w1:p1", "hello world"],
                ["pane", "send-keys", "w1:p1", "enter"],
            ],
        )
        for fail, msg, reason, count in [
            ("hi", "hi", "pane unavailable", 1),
            ("-session=test", "--session=test", "leading '-' sent", 2),
            ("enter", "hi", "text sent, Enter failed", 2),
        ]:
            fail_code = f"if argv[-1] == {fail!r}:\n    print(json.dumps({{'error': {{'message': 'pane unavailable'}}}})); sys.exit(1)\n"
            self.intercept(tool, fail_code)
            start = len(self.calls(log))
            result = self.cli("send", "herdr:w1:p1", "--", msg, code=6)
            self.assertEqual(result.stdout, "")
            self.assertIn(reason, result.stderr)
            self.assertEqual(
                len([c for c in self.calls(log)[start:] if c[1].startswith("send-")]), count
            )

    def test_rex_failure_stages(self):
        tool = self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "cat")])],
            process={rex_block_id(1): rex_process("cat")},
            echo=[rex_block_id(1)],
        )
        # Text send failure: nothing was delivered.
        self.intercept(tool, "if argv[1] == 'send':\n    print('send failed', file=sys.stderr); sys.exit(1)")
        result = self.cli("send", "rex:" + rex_block_id(1), "hi", code=6)
        self.assertIn("未確認", result.stderr)
        self.assertIn("send failed", result.stderr)
        self.assertEqual(result.stdout, "")
        # Enter failure after the text was delivered.
        self.intercept(tool, "if argv[1] == 'send-key':\n    print('enter failed', file=sys.stderr); sys.exit(1)")
        result = self.cli("send", "rex:" + rex_block_id(1), "hi", code=6)
        self.assertIn("text sent, Enter failed", result.stderr)
        self.assertIn("enter failed", result.stderr)

    def test_enter_timeout_diagnostic(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "cat")])],
            process={rex_block_id(1): rex_process("cat")},
            echo=[rex_block_id(1)],
        )
        self.customize_host("""import subprocess
original=subprocess.run
def deliver(argv,**kwargs):
    if argv[:3]==['rex','--autostart=false','send-key']:
        raise subprocess.TimeoutExpired(argv,kwargs['timeout'])
    return original(argv,**kwargs)
subprocess.run=deliver
""")
        result = self.cli("send", "rex:" + rex_block_id(1), "private-message", code=6)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)
        for fragment in (
            "text sent, Enter failed",
            "timed out after 5 seconds",
        ):
            self.assertIn(fragment, result.stderr)
        self.assertNotIn("private-message", result.stderr)

    def test_enter_ack_without_submission_is_unconfirmed(self):
        herdr = self.fake.install_herdr_stub(snapshot=sample_herdr_snapshot())
        rex = self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "cat")])],
            process={rex_block_id(1): rex_process("cat")},
            echo=[rex_block_id(1)],
        )
        hlog = self.intercept(herdr, "if argv[:2] == ['pane','send-keys']: sys.exit(0)")
        rlog = self.intercept(rex, "if argv[1] == 'send-key': sys.exit(0)")
        for target in ("herdr:w1:p1", "rex:" + rex_block_id(1)):
            result = self.cli("send", target, "still editing", code=6)
            self.assertIn("未確認", result.stderr)
            self.assertEqual(result.stdout, "")
        self.assertEqual(sum(c[:2] == ["pane", "send-keys"] for c in self.calls(hlog)), 1)
        self.assertEqual(sum(c[1] == "send-key" for c in self.calls(rlog)), 1)

    def test_stage_requires_visible_change_even_with_transport_ack(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
            captures={rex_block_id(1): (0, "› already here", "")},
        )
        result = self.cli("send", "--no-enter", "rex:" + rex_block_id(1), "already here", code=6)
        self.assertIn("未確認", result.stderr)
        writes = [cmd for cmd in self.fake.rex_calls() if cmd[1] == "send"]
        self.assertEqual([cmd[-1] for cmd in writes], ["already here"])

    def test_old_transcript_and_changed_footer_are_not_submission(self):
        from src.agent_sessions.observe import submitted
        before = "› repeat\n• previous answer\n›\n? for shortcuts"
        draft = "› repeat\n• previous answer\n› repeat\nusage 42%"
        self.assertFalse(submitted(before, draft, "repeat"))
        self.assertFalse(submitted(before, before.replace("shortcuts", "help"), "repeat"))
        self.assertTrue(submitted(before, "› repeat\n• previous answer\n› repeat\n›", "repeat"))

    def test_missing_initial_capture_prevents_delivery(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "cat")])],
            process={rex_block_id(1): rex_process("cat")},
            captures={rex_block_id(1): (1, "", "unavailable")},
        )
        result = self.cli("send", "rex:" + rex_block_id(1), "hello", code=6)
        self.assertIn("nothing sent", result.stderr)
        self.assertFalse(any(cmd[1] == "send" for cmd in self.fake.rex_calls()))

    def test_unrelated_output_suffix_cannot_confirm_short_input(self):
        from src.agent_sessions.observe import staged, submitted
        self.assertFalse(staged("Loading", "Ready", "y"))
        self.assertFalse(submitted("Loading", "Ready\nReady", "y"))
        self.assertTrue(staged("› prefix", "› prefixy", "y"))
        self.assertTrue(submitted("prefix", "prefixy\nprefixy", "y"))
