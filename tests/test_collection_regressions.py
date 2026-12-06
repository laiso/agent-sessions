import json
import unicodedata

from tests.cli_cases import CliCase
from tests.helpers import (
    app_client,
    rex_block,
    rex_block_id,
    rex_process,
    rex_session,
    sample_herdr_process_info,
    sample_herdr_snapshot,
)


class CollectionTests(CliCase):
    def test_partial_sources_and_errors(self):
        absent = self.cli("--format", "json", code=3)
        self.assertEqual(json.loads(absent.stdout), [])
        self.assertEqual(
            [line.split(": ", 2)[1] for line in absent.stderr.splitlines()], ["herdr", "rex"]
        )
        self.fake.install_rex_stub(
            ls_rc=4,
            ls_stderr="Error: no Rex server is running at /run/user/1000/rex/server.sock, and autostart is disabled\n",
        )
        for out, err, expected in [
            ("", "error\ndetails", "error details"),
            ('{"error":1}', "", '{"error":1}'),
            ('{"error":{"message":"offline"}}', "warning", "offline"),
            ("", "plain", "plain"),
        ]:
            self.fake.install_script(
                "herdr", f"import sys\nprint({out!r}); print({err!r},file=sys.stderr); sys.exit(1)"
            )
            result = self.cli("--no-header")
            self.assertEqual(result.stdout, "No sessions found.\n")
            self.assertEqual(result.stderr, f"agent-sessions: herdr: {expected}\n")
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
        )
        self.assertIn(
            "agent-sessions: herdr: plain", self.cli("send", "--dry-run", "demo", "hi", code=3).stderr
        )
        self.cli("send", "herdr:missing", "hi", code=3)
        self.cli("send", "rex:missing", "hi", code=4)

    def test_snapshot_mapping_and_partial_info(self):
        snap = sample_herdr_snapshot()
        data = snap["result"]["snapshot"]
        first, last = data["panes"]
        first.update(label="shared", display_agent="TEST", foreground_cwd="/foreground")
        middle = dict(first, pane_id="w1:p2", agent_status="blocked")
        last.update(label="shared", agent_status="done")
        data["panes"] = [last, middle, first]
        self.fake.install_herdr_stub(snapshot=snap, process_info=sample_herdr_process_info())
        a, b, c = self.rows("--source", "herdr")
        self.assertEqual(
            (a["pane"], a["agent"], a["cwd"], a["focused"]), ("shared", "TEST", "/foreground", True)
        )
        self.assertIsNotNone(a["command"])
        self.assertEqual((b["pane"], b["command"], b["status"]), ("shared#w1:p2", None, "blocked"))
        self.assertEqual((c["pane"], c["status"]), ("shared", "done"))

    def test_minimal_snapshot(self):
        self.fake.install_herdr_stub(
            snapshot={"result": {"snapshot": {"panes": [{"pane_id": "p", "workspace_id": "w"}]}}}
        )
        (row,) = self.rows("--source", "herdr")
        self.assertEqual(
            [row[k] for k in ("session", "pane", "agent", "status", "cwd", "focused")],
            ["w", "p", None, "unknown", None, False],
        )

    def test_invalid_snapshot_and_info(self):
        for raw in ("{", "null", "{}", '{"result":{"snapshot":{"panes":[{}]}}}'):
            self.fake.install_script("herdr", f"print({raw!r})")
            self.cli("--source", "herdr", code=3)
        snap = json.dumps(sample_herdr_snapshot())
        for raw in ("{", "null", '{"result":{"process_info":{"foreground_processes":[]}}}'):
            self.fake.install_script(
                "herdr", f"import sys\nprint({snap!r} if sys.argv[1]=='api' else {raw!r})"
            )
            self.assertTrue(all(r["command"] is None for r in self.rows("--source", "herdr")))

    def test_unicode_width(self):
        path = str(self.fake.home_dir / "work/日本語日本語")
        self.fake.install_rex_stub(
            sessions=[rex_session("開発", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("日本語" * 5, argv0="日本語" * 5, cwd=path)},
        )

        def width(s):
            return sum(2 if unicodedata.east_asian_width(c) in ("F", "W") else 1 for c in s)

        full = self.cli("--source", "rex").stdout
        limit = max(map(width, full.splitlines())) - 10
        header, line = self.cli("--source", "rex", "--width", str(limit)).stdout.splitlines()
        self.assertIn("~/work/日本語日本語", line)
        self.assertEqual(width(header[: header.index("CWD")]), width(line[: line.index("~/")]))
        self.assertLessEqual(width(line), limit)
        tiny = self.cli("--source", "rex", "--width", "1", "--no-header").stdout.rstrip()
        self.assertIn("日本語…", tiny)
        self.assertTrue(tiny.endswith("…"))
        self.assertIn("開発", self.cli("--source", "rex", "--format", "json").stdout)

    def test_rex_list_errors(self):
        for msg in (
            "Error: no Rex server is running at /run/user/1000/rex/server.sock, and autostart is disabled",
            "Error: REX_SERVER: no Rex server is running at /tmp/private/server.sock, and autostart is disabled",
        ):
            self.fake.install_rex_stub(ls_rc=4, ls_stderr=msg + "\n")
            self.assertEqual(self.rows("--source", "rex"), [])
        self.fake.install_script("rex", "print('malformed')")
        self.cli("--source", "rex", code=3)
        self.fake.install_script("rex", "print('{\"sessions\": [{}]}')")
        self.cli("--source", "rex", code=3)
        # A session view that is not valid JSON fails the source.
        self.fake.install_rex_stub(sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])])
        tool = self.fake.bin_dir / "rex"
        self.intercept(tool, "if argv[1:3] == ['session', 'inspect']:\n    print('not json'); sys.exit(0)")
        self.cli("--source", "rex", code=3)

    def test_rex_block_order_and_non_terminal_blocks(self):
        windows = [
            {"window_id": "window:w2", "focused_block_id": rex_block_id(3),
             "layers": [{"kind": "tiled", "blocks": [
                 rex_block(3, "editor"),
                 rex_block(4, "files", creator_name="com.superlogical.fs"),
             ]}]},
            {"window_id": "window:w1", "focused_block_id": rex_block_id(1),
             "layers": [{"kind": "tiled", "blocks": [rex_block(1, "zsh"), rex_block(2, "logs")]}]},
        ]
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[], windows=windows,
                                  active_window_id="window:w2", clients=[app_client()])],
            process={
                rex_block_id(1): rex_process("zsh"),
                rex_block_id(2): rex_process("cat"),
                rex_block_id(3): rex_process("vim"),
            },
        )
        rows = self.rows("--source", "rex")
        # Server window order is preserved; non-terminal blocks are not panes.
        self.assertEqual([r["pane"] for r in rows], ["editor", "zsh", "logs"])
        self.assertEqual([r["status"] for r in rows], ["running", "shell", "running"])
        # Only the active window's focused block is focused, and only with a real client.
        self.assertEqual([r["focused"] for r in rows], [True, False, False])

    def test_rex_agent_detection_from_process(self):
        cases = [
            (rex_process("claude", argv0="claude"), None, "claude", "claude"),
            (rex_process("node", argv0="node", script="/dir with spaces/claude"), None,
             "claude", "node /dir with spaces/claude"),
            (rex_process("node", argv0="node", script="/x/app.js"), None, None, "node /x/app.js"),
            (rex_process("python3", argv0="python3", script="/x/aider"), None, "aider", "python3 /x/aider"),
            (rex_process("vim", argv0="vim"), None, None, "vim"),
            (rex_process("gemini", argv0="gemini"), None, "gemini", "gemini"),
            (rex_process("antigravity", argv0="agy", invoked_path="/opt/agy"), None, "agy", "agy"),
            (rex_process("qwen-1.0.0-preview.2", argv0="/home/tester/.local/bin/qwen"), None,
             "qwen", "/home/tester/.local/bin/qwen"),
            (rex_process("node", argv0="node", script="/x/cli-entry.js"),
             [{"state": "idle", "app": "qwen-code", "updated_at": "t"}],
             "qwen", "node /x/cli-entry.js"),
            (rex_process("codex", argv0="codex", dead=True), None, "codex", "codex"),
        ]
        blocks = [rex_block(i + 1, f"b{i}") for i in range(len(cases))]
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=blocks, focused=rex_block_id(1), clients=[app_client()])],
            process={rex_block_id(i + 1): proc for i, (proc, _, _, _) in enumerate(cases)},
            status={rex_block_id(i + 1): {"records": rec} for i, (_, rec, _, _) in enumerate(cases) if rec},
            captures={rex_block_id(i + 1): (0, "agent starting", "") for i in range(len(cases))},
        )
        rows = self.rows("--source", "rex")
        self.assertEqual([(r["agent"], r["command"]) for r in rows],
                         [(agent, command) for _, _, agent, command in cases])
        self.assertEqual(rows[-1]["status"], "dead")
        self.assertTrue(rows[0]["focused"])
        self.assertFalse(rows[1]["focused"])

    def test_rex_multi_session_scope_and_disconnected_client(self):
        self.fake.install_rex_stub(
            sessions=[
                rex_session("alpha", session_id="session:s1", blocks=[rex_block(1, "main")],
                            clients=[app_client(connection_state="disconnected")]),
                rex_session("beta", session_id="session:s2", blocks=[rex_block(2, "worker")],
                            clients=[app_client(connection_state="connected")]),
            ],
            process={
                rex_block_id(1): rex_process("bash", argv0="-bash"),
                rex_block_id(2): rex_process("qwen-1.0.0", argv0="/usr/local/bin/qwen"),
            },
            echo=[rex_block_id(2)],
        )
        first, second = self.rows("--source", "rex")
        self.assertEqual((first["session"], first["status"], first["focused"]), ("alpha", "shell", False))
        self.assertEqual((second["session"], second["agent"], second["focused"]), ("beta", "qwen", True))
        self.cli("send", "rex:beta", "ping")
        self.assertIn("ping", self.rows("read", "rex:beta")[0]["body"])

    def test_rex_process_fallback(self):
        # A block whose process cannot be read stays listed with unknown details.
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell"), rex_block(2, "other")])],
            process={rex_block_id(2): rex_process("bash")},
        )
        rows = self.rows("--source", "rex")
        self.assertEqual((rows[0]["command"], rows[0]["agent"], rows[0]["status"], rows[0]["cwd"]),
                         (None, None, "running", None))
        self.assertEqual(rows[1]["status"], "shell")

    def test_rex_reported_program_status(self):
        states = [
            ([{"state": "working", "updated_at": "t"}], "working"),
            ([{"state": "blocked", "kind": "permission", "updated_at": "t"}], "blocked"),
            ([{"state": "done", "updated_at": "t"}], "done"),
            ([{"state": "idle", "updated_at": "t"}], "idle"),
            ([{"state": "error", "updated_at": "t"}], "unknown"),
            ([{"state": "idle", "updated_at": "t"},
              {"id": "worker", "state": "working", "updated_at": "t"}], "idle"),
            ([{"id": "worker", "state": "blocked", "updated_at": "t"}], "blocked"),
        ]
        blocks = [rex_block(i + 1, f"b{i}") for i in range(len(states))]
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=blocks)],
            process={rex_block_id(i + 1): rex_process("codex", argv0="codex") for i in range(len(states))},
            status={rex_block_id(i + 1): {"records": records} for i, (records, _) in enumerate(states)},
        )
        rows = self.rows("--source", "rex")
        self.assertEqual([r["status"] for r in rows], [expected for _, expected in states])

    def test_rex_reported_status_without_a_recognized_agent(self):
        # Any program may report OSC 7501 status, not only recognized agents.
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "build")])],
            process={rex_block_id(1): rex_process("cargo", argv0="cargo")},
            status={rex_block_id(1): {"records": [{"state": "working", "updated_at": "t"}]}},
        )
        (row,) = self.rows("--source", "rex")
        self.assertEqual((row["agent"], row["status"]), (None, "working"))

    def test_capture_contract(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
            captures={rex_block_id(1): (0, "\n\n", "")},
        )
        self.assertEqual(self.cli("read", "rex:" + rex_block_id(1)).stdout, "No output.\n")
        format_calls = [c for c in self.fake.rex_calls() if c[1:3] == ["block", "call"] and "format" in c]
        self.assertTrue(format_calls)
        fmt_idx = format_calls[-1].index("format")
        self.assertEqual(json.loads(format_calls[-1][fmt_idx + 1]),
                         {"format": "text", "unwrap": True, "max_bytes": 1})
        self.assertEqual(format_calls[-1][fmt_idx - 4:fmt_idx],
                         ["-s", "session:s1", "-b", rex_block_id(1)])
        raw = "日本\u2067a\u2069\u202eb\u202c👩\u200d💻\x1b]8;;url\x07link\x1b]8;;\x07\n\n"
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
            captures={rex_block_id(1): (0, "old\n\n" + raw, "")},
        )
        body = self.rows("read", "--limit", "2", "rex:" + rex_block_id(1))[0]["body"]
        self.assertEqual(body, "\n" + raw.split("\n")[0])
        self.assertTrue(
            self.cli("read", "--limit", "2", "rex:" + rex_block_id(1)).stdout.endswith(
                "   \n   日本ab👩\u200d💻link\n"
            )
        )
        self.fake.install_herdr_stub(
            snapshot=sample_herdr_snapshot(), pane_read={"w1:p1": (0, "ok", "")}
        )
        self.cli("read", "--limit", "2", "herdr:w1:p1")
        self.assertEqual(
            self.fake.herdr_calls()[-1],
            ["pane", "read", "w1:p1", "--source", "recent", "--lines", "2", "--format", "text"],
        )

    def test_rex_agent_waiting_finished_and_working_screens(self):
        screens = ["›\n? for shortcuts", "─ Worked for 2m ─\n›",
                   "• Working (12s • esc to interrupt)\n›", "agent starting",
                   "─ Worked for 2m ─\n›", "❯ Yes\nEnter to confirm",
                   "› previous question\n• streaming partial output", "› question\n• Answer\n›",
                   "› explain esc to interrupt\n• Answer\n›", "› explain enter to confirm"]
        blocks = [rex_block(i + 1, f"b{i}") for i in range(len(screens))]
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=blocks, focused=rex_block_id(5), clients=[app_client()])],
            process={rex_block_id(i + 1): rex_process("codex", argv0="codex") for i in range(len(screens))},
            captures={rex_block_id(i + 1): (0, text, "") for i, text in enumerate(screens)},
        )
        self.assertEqual([r["status"] for r in self.rows("--source", "rex", "--agents-only")],
                         ["idle", "done", "running", "running", "idle", "blocked", "running", "done", "done", "idle"])
