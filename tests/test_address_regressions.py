from tests.cli_cases import CliCase
from tests.helpers import rex_block, rex_block_id, rex_process, rex_session


class AddressTests(CliCase):
    def herdr(self, names, workspace="a/b"):
        panes = [
            dict(workspace_id=workspace, pane_id=f"w1:p{i}", label=name)
            for i, name in enumerate(names)
        ]
        self.fake.install_herdr_stub(snapshot={"result": {"snapshot": {"panes": panes}}})

    def target_id(self, target):
        return self.rows("send", "--dry-run", target, "hello")["target"]["pane_id"]

    def test_address_resolution(self):
        self.herdr(["first", "first", "foo/bar"])
        self.fake.install_rex_stub(
            sessions=[rex_session("dev:server", blocks=[rex_block(1, "main"), rex_block(2, "other")],
                                  focused=rex_block_id(1))],
            process={rex_block_id(1): rex_process("cat"), rex_block_id(2): rex_process("cat")},
        )
        for address in ("herdr:a/b/first", "a/b/first", "herdr:w1:p0"):
            self.assertEqual(self.target_id(address), "w1:p0")
        self.assertEqual(self.target_id("herdr:a/b/first#w1:p1"), "w1:p1")
        self.assertEqual(self.target_id("herdr:a/b/foo/bar"), "w1:p2")
        for address in (
            "rex:dev:server",
            "dev:server",
            "rex:" + rex_block_id(1),
            "dev:server/main",
            "rex:dev:server/main",
        ):
            self.assertEqual(self.target_id(address), rex_block_id(1))
        for address in ("rex:dev:server/other", "dev:server/other"):
            self.assertEqual(self.target_id(address), rex_block_id(2))
        self.herdr(["one"], "a/b/first")
        self.assertEqual(self.target_id("herdr:a/b/first"), "w1:p0")
        self.fake.install_rex_stub(
            sessions=[rex_session("a/b/first", blocks=[rex_block(1, "one")])],
            process={rex_block_id(1): rex_process("cat")},
        )
        self.assertEqual(self.target_id("rex:a/b/first"), rex_block_id(1))
        self.herdr(["x"])
        self.fake.install_rex_stub(
            sessions=[rex_session("a/b", blocks=[rex_block(3, "foo/bar")])],
            process={rex_block_id(3): rex_process("cat")},
        )
        for address in ("rex:a/b/foo/bar", "a/b/foo/bar"):
            self.assertEqual(self.target_id(address), rex_block_id(3))
        self.herdr(["one"], "w1:p9")
        self.fake.install_rex_stub(
            sessions=[rex_session("block:00000000-0000-0000-0000-000000000099",
                                  blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
        )
        for address in ("rex:block:00000000-0000-0000-0000-000000000099", "herdr:w1:p9"):
            self.cli("send", "--dry-run", address, "hi", code=4)

        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("sh", dead=True)},
        )
        for target in ("rex:" + rex_block_id(1), "demo", "demo/shell"):
            self.assertIn("dead", self.cli("send", "--dry-run", target, "hi", code=4).stderr)

    def test_candidate_addresses(self):
        self.herdr([str(i) for i in range(7)])
        self.fake.install_rex_stub(
            sessions=[rex_session("a/b/0", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("cat")},
        )
        hints = [f"  herdr:a/b/{i}  (herdr:w1:p{i})" for i in range(7)]
        rex_hint = f"  rex:a/b/0/shell  (rex:{rex_block_id(1)})"
        for i in range(7):
            self.assertEqual(self.target_id(f"herdr:w1:p{i}"), f"w1:p{i}")
        self.assertEqual(self.target_id("rex:" + rex_block_id(1)), rex_block_id(1))
        for command in ("read", "send"):

            def check(target, code, expected):
                args = (
                    [command, target] if command == "read" else [command, "--dry-run", target, "hi"]
                )
                result = self.cli(*args, code=code)
                self.assertEqual(result.stderr.splitlines()[1:], expected)

            check("herdr:a/b", 5, ["candidates:", *hints])
            check("herdr:a/b/MISSING", 4, ["did you mean:", *hints[:5]])
            check("herdr:A/b/0", 4, [])
            check("a/b/0", 5, ["candidates:", hints[0], rex_hint])
            check("rex:a/b/0/MISSING", 4, ["did you mean:", rex_hint])


class RexTargetTests(CliCase):
    def test_duplicate_labels_get_an_id_suffix(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell"), rex_block(2, "shell")])],
            process={rex_block_id(1): rex_process("cat"), rex_block_id(2): rex_process("cat")},
        )
        rows = self.rows("--source", "rex")
        self.assertEqual([r["pane"] for r in rows], ["shell", "shell#" + rex_block_id(2)])
        self.assertEqual(self.rows("send", "--dry-run", "rex:demo/shell", "hi")["target"]["pane_id"],
                         rex_block_id(1))
        self.assertEqual(
            self.rows("send", "--dry-run", "rex:demo/shell#" + rex_block_id(2), "hi")["target"]["pane_id"],
            rex_block_id(2))

    def test_same_session_label_in_two_sessions_is_ambiguous(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("dup", "session:s1", blocks=[rex_block(1, "shell")]),
                      rex_session("dup", "session:s2", blocks=[rex_block(2, "other")])],
            process={rex_block_id(1): rex_process("cat"), rex_block_id(2): rex_process("cat")},
        )
        for target in ("dup", "rex:dup"):
            result = self.cli("send", "--dry-run", target, "hi", code=5)
            self.assertIn("(rex:" + rex_block_id(1) + ")", result.stderr)
            self.assertIn("(rex:" + rex_block_id(2) + ")", result.stderr)
        self.assertEqual(self.rows("send", "--dry-run", "rex:dup/shell", "hi")["target"]["pane_id"],
                         rex_block_id(1))

    def test_dead_block_remains_read_only(self):
        self.fake.install_rex_stub(
            sessions=[rex_session("demo", blocks=[rex_block(1, "shell")])],
            process={rex_block_id(1): rex_process("sh", dead=True)},
            captures={rex_block_id(1): (0, "finished", "")},
        )
        self.assertIn("finished", self.cli("read", "rex:" + rex_block_id(1)).stdout)
        self.assertIn("dead", self.cli("send", "--dry-run", "rex:" + rex_block_id(1), "hi", code=4).stderr)

    def test_duplicate_herdr_ids_stay_ambiguous(self):
        panes = [dict(workspace_id=w, pane_id="w1:p1", label="one") for w in ("a", "b")]
        self.fake.install_herdr_stub(snapshot={"result": {"snapshot": {"panes": panes}}})
        for args in (["read", "herdr:w1:p1"], ["send", "--dry-run", "herdr:w1:p1", "hi"]):
            self.cli(*args, code=5)
