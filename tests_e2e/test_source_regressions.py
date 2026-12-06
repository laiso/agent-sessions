"""Live comparisons with the source CLIs and Rex process discovery.

All Rex mutations run on a disposable private server (IsolatedRexServer);
the default server and its live sessions are only ever read.
"""

import json
import os
import platform
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import READ_SCHEMA_KEYS, REPO_ROOT as ROOT, clean_base_env, run_cli
from test_live_spec import IsolatedRexServer

SESSION = "test-processes"
APPIMAGE = Path.home() / ".local/opt/orca/orca.AppImage"
MAC_BUNDLE = Path("Applications/Orca.app/Contents/Resources/bin/orca")


class LiveReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(
            prefix="as-e2e-", dir="/tmp" if platform.system() == "Darwin" else None
        )
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = clean_base_env()

    def unavailable(self, reason):
        if os.environ.get("E2E_REQUIRE_ALL") == "1":
            self.fail(reason)
        self.skipTest(reason)

    def command(self, *argv, env=None, timeout=35, text=True):
        return subprocess.run(
            argv,
            cwd=ROOT,
            env=self.env if env is None else env,
            text=text,
            capture_output=True,
            timeout=timeout,
        )

    def cli(self, *args, env=None, observe=False):
        result = run_cli(list(args), env=self.env if env is None else env,
                         instrumentation=ROOT / "tests_e2e/observe" if observe else None)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def reference(self, *argv, env=None):
        try:
            result = self.command(*argv, env=env, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.unavailable(f"{argv[0]} unavailable: {exc}")
        if result.returncode:
            self.unavailable(f"{argv[0]} returned {result.returncode}: {result.stderr.strip()}")
        try:
            return json.loads(result.stdout)
        except ValueError:
            self.unavailable(f"{argv[0]} did not return a JSON reference")

    def snapshot(self):
        data = self.reference("herdr", "api", "snapshot")["result"]["snapshot"]
        if not data["panes"]:
            self.unavailable("Herdr has no panes")
        return data

    def orca_binary(self):
        paths = (
            [Path("/") / MAC_BUNDLE, Path.home() / MAC_BUNDLE]
            if platform.system() == "Darwin"
            else [APPIMAGE]
        )
        for path in paths:
            try:
                info = path.stat()
            except OSError:
                continue
            if (
                stat.S_ISREG(info.st_mode)
                and info.st_uid in (0, os.geteuid())
                and not info.st_mode & 0o022
                and os.access(path, os.X_OK)
            ):
                return path
        self.unavailable("no eligible Orca application at a known location")

    def bots(self, *, allow_empty=False, binary=None):
        data = self.reference(str(binary or self.orca_binary()), "bot", "list", "--json")
        if not isinstance(data, dict) or data.get("ok") is not True:
            self.unavailable("Orca bot list unavailable")
        result = data.get("result")
        bots = result.get("bots") if isinstance(result, dict) else None
        if not isinstance(bots, list) or not all(
            isinstance(b, dict) and isinstance(b.get("name"), str) for b in bots
        ):
            self.unavailable("Orca bot list is malformed")
        if not bots and not allow_empty:
            self.unavailable("Orca has no bots")
        return bots

    def rex_server(self):
        if not Path("/usr/bin/rex").exists() and not any(
            os.access(Path(p) / "rex", os.X_OK) for p in os.environ.get("PATH", "").split(":") if p
        ):
            self.unavailable("rex is not installed")
        return self.enterContext(IsolatedRexServer())

    def discovery_env(self):
        # Keep the test interpreter even if the system Python is older (e.g. macOS).
        env = dict(self.env, PATH="/usr/bin:/bin")
        if platform.system() == "Darwin":
            tools = self.tmp / "bin"
            tools.mkdir()
            (tools / "python3").symlink_to(sys.executable)
            env["PATH"] = f"{tools}:{env['PATH']}"
        for name in ("ORCA_CLI_COMMAND", "AGENT_SESSIONS_ORCA"):
            env.pop(name, None)
        return env

    def check_appimage_route(self, directory, *, stale_shim):
        bots = self.bots()
        config = directory / "config"
        config.mkdir()
        log = directory / "launches.jsonl"
        env = dict(
            self.env,
            PATH="/usr/bin:/bin",
            XDG_CONFIG_HOME=str(config),
            AGENT_SESSIONS_E2E_EXEC_LOG=str(log),
        )
        for name in ("AGENT_SESSIONS_ORCA", "ORCA_CLI_COMMAND"):
            env.pop(name, None)

        # The AppImage needs the running app's runtime metadata from the real config.
        real_runtime = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "orca" / "orca-runtime.json"
        (config / "orca").mkdir(parents=True, exist_ok=True)
        if real_runtime.exists():
            (config / "orca" / "orca-runtime.json").symlink_to(real_runtime)

        expected = []
        if stale_shim:
            shim = config / "orca/linux-orca-cli-shim/orca"
            shim.parent.mkdir(parents=True)
            shim.write_text("#!/bin/sh\nprintf 'Orca CLI is unavailable\\n' >&2\nexit 1\n")
            shim.chmod(0o700)
            expected.append([str(shim), "bot", "list", "--json"])
        expected.extend(
            [[str(APPIMAGE), "bot", "list", "--json"], [str(APPIMAGE), "worktree", "ps", "--json"]]
        )

        started = time.monotonic()
        result = run_cli(["--source", "orca", "--format", "json"], env=env, instrumentation=ROOT / "tests_e2e/observe")
        elapsed = time.monotonic() - started
        launches = (
            [json.loads(line) for line in log.read_text().splitlines()] if log.is_file() else []
        )
        # Orca failures are silent by design, so a failure here must carry its own evidence.
        diagnostics = (
            f"\nexit={result.returncode} elapsed={elapsed:.1f}s"
            f"\nlaunch count={len(launches)}"
            f"\nlaunches={launches!r}"
        )
        self.assertEqual(result.returncode, 0, diagnostics)
        rows = json.loads(result.stdout)
        self.assertTrue(log.is_file(), "the CLI did not record any launches" + diagnostics)
        self.assertEqual(launches, [["launch", argv[0], argv] for argv in expected], diagnostics)
        self.assertCountEqual([r["session"] for r in rows], [b["name"] for b in bots], diagnostics)

    @unittest.skipUnless(platform.system() in ("Darwin", "Linux"), "requires macOS or Linux")
    def test_rex_process_reference(self):
        srv = self.rex_server()
        srv.new_session(SESSION, "sleep", "304")
        deadline = time.monotonic() + 5
        while True:
            blocks = srv.rex("block", "ls", "-s", SESSION, "--json", "--short=false")
            entries = json.loads(blocks.stdout)["blocks"]
            if entries:
                break
            if time.monotonic() >= deadline:
                self.fail("the disposable session has no block")
            time.sleep(0.05)
        block_id = entries[0]["block_id"]
        deadline = time.monotonic() + 5
        while True:
            process = json.loads(srv.rex("block", "call", "-b", block_id, "process").stdout)
            foreground = process.get("foreground") or {}
            if foreground.get("name") == "sleep":
                break
            if time.monotonic() >= deadline:
                self.fail(f"sleep never became foreground: {process!r}")
            time.sleep(0.05)

        log = self.tmp / "launches.jsonl"
        env = dict(srv.env, AGENT_SESSIONS_E2E_EXEC_LOG=str(log))
        rows = json.loads(self.cli("--source", "rex", "--format", "json", env=env, observe=True))
        self.assertCountEqual(
            [(r["session"], r["pane_id"]) for r in rows], [(SESSION, block_id)]
        )
        (row,) = rows
        self.assertEqual(row["command"], foreground.get("argv0") or foreground.get("name"))
        self.assertIsNone(row["agent"])
        self.assertEqual(row["status"], "running")
        self.assertEqual(row["cwd"], foreground.get("cwd"))
        launches = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(launches[0], ["launch", "rex", ["rex", "--autostart=false", "ls", "--json", "--short=false"]])
        self.assertTrue(all(entry[1] == "rex" for entry in launches))

        preview = self.cli("send", "--dry-run", "rex:" + SESSION, "test preview", env=srv.env)
        self.assertIn(f"({block_id})", preview)
        (terminal,) = json.loads(self.cli("read", "--format", "json", "rex:" + block_id, env=srv.env))
        self.assertEqual(set(terminal), READ_SCHEMA_KEYS)

    def test_rex_reference_and_reported_status(self):
        srv = self.rex_server()
        srv.new_session("e2e-ref", "sh", "-c", "printf 'REF-LINE-1\\nREF-LINE-2\\n'; exec cat")
        srv.new_session(
            "e2e-status", "sh", "-c",
            "printf '\\033]7501;state=working:app=e2e\\007'; exec cat",
        )
        time.sleep(0.5)
        listing = json.loads(srv.rex("ls", "--json", "--short=false").stdout)["sessions"]
        rows = json.loads(self.cli("--source", "rex", "--format", "json", env=srv.env))
        self.assertCountEqual(
            [(r["session"], r["pane_id"]) for r in rows],
            [(s["label"], srv.block_id(s["label"])) for s in listing],
        )
        by_session = {r["session"]: r for r in rows}
        self.assertEqual(by_session["e2e-status"]["status"], "working")
        self.assertEqual(by_session["e2e-ref"]["status"], "running")

        # The CLI read must agree with a direct rex capture of the same block.
        block = srv.block_id("e2e-ref")
        direct = srv.rex("capture", "-b", block, "--format", "text", "--trim").stdout
        last = direct.rstrip("\n").split("\n")[-1]
        records = json.loads(self.cli("read", "--format", "json", "rex:" + block, env=srv.env))
        self.assertEqual(len(records), 1)
        self.assertEqual(set(records[0]), READ_SCHEMA_KEYS)
        self.assertIn(last, records[0]["body"].split("\n"))

    @unittest.skipUnless(platform.system() == "Darwin", "not macOS")
    def test_mac_bundle_launches(self):
        binary = self.orca_binary()
        bots = self.bots(binary=binary, allow_empty=True)
        home = Path.home()
        if (home / ".local/bin/orca").exists():
            # Hide the registered shim but keep access to the application and its state.
            home = self.tmp / "home"
            home.mkdir()
            for name in ("Applications", "Library", ".orca", ".config"):
                (home / name).symlink_to(Path.home() / name, target_is_directory=True)
        log = self.tmp / "launches.jsonl"
        env = dict(
            self.discovery_env(),
            HOME=str(home),
            AGENT_SESSIONS_E2E_EXEC_LOG=str(log),
        )
        # Orca alone also returns [] and exits 0 on failure. With the other
        # sources unavailable, "all" exits 0 only if it read a valid bot list.
        for name in ("herdr", "rex"):
            stub = self.tmp / name
            stub.write_text("#!/bin/sh\nexit 1\n")
            stub.chmod(0o700)
        env["PATH"] = f"{self.tmp}:{env['PATH']}"
        rows = json.loads(self.cli("--source", "all", "--format", "json", env=env, observe=True))
        self.assertCountEqual([r["session"] for r in rows], [b["name"] for b in bots])
        expected = str(binary if binary == Path("/") / MAC_BUNDLE else home / MAC_BUNDLE)
        # The state query runs only when there are bots (same rule on every OS).
        queries = [("bot", "list")] + ([("worktree", "ps")] if bots else [])
        launches = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([exe for _, exe, _ in launches[:2]], ["herdr", "rex"])
        self.assertEqual(
            launches[2:], [["launch", expected, [expected, *query, "--json"]] for query in queries]
        )

    def test_decoy_never_runs(self):
        marker = self.tmp / "invoked"
        fake = self.tmp / "orca"
        fake.write_text('#!/bin/sh\n: > "$E2E_MARKER"\n')
        fake.chmod(0o700)
        env = dict(
            self.discovery_env(),
            HOME=str(self.tmp),
            XDG_CONFIG_HOME=str(self.tmp),
            E2E_MARKER=str(marker),
        )
        env["PATH"] = f"{self.tmp}:{env['PATH']}"
        rows = json.loads(self.cli("--source", "orca", "--format", "json", env=env))
        if platform.system() != "Darwin":
            self.assertEqual(rows, [])  # Darwin can still discover a system-wide bundle.
        self.assertFalse(marker.exists())

    def test_real_table_order(self):
        self.snapshot()
        self.bots()
        srv = self.rex_server()
        srv.new_session(SESSION, "cat")
        time.sleep(0.3)
        rows = json.loads(self.cli("--format", "json", env=srv.env))
        table = self.cli("--width", "200", env=srv.env).splitlines()
        for sources in ([r["source"] for r in rows], [line.split()[0] for line in table[1:]]):
            self.assertEqual(list(dict.fromkeys(sources)), ["herdr", "rex", "orca"])
            self.assertEqual(sources, sorted(sources, key=["herdr", "rex", "orca"].index))

    def test_live_missing_targets(self):
        srv = self.rex_server()
        srv.new_session(SESSION, "cat")
        self.snapshot()
        self.bots()
        for target in ("orca:no-such-bot", "rex:no-such", "herdr:no-such/1"):
            with self.subTest(target=target):
                self.assertEqual(self.command("./agent-sessions", "read", target, env=srv.env).returncode, 4)
        env = dict(srv.env, AGENT_SESSIONS_ORCA=str(self.tmp / "missing-cli"))
        self.assertEqual(
            self.command("./agent-sessions", "read", "orca:claude", env=env).returncode, 3
        )
        for name in ("herdr", "rex"):
            stub = self.tmp / name
            stub.write_text("#!/bin/sh\nexit 1\n")
            stub.chmod(0o700)
        env["PATH"] = str(self.tmp) + os.pathsep + env["PATH"]
        self.assertEqual(self.command("./agent-sessions", "read", "no-such", env=env).returncode, 3)

    def test_mailbox_flags_by_id(self):
        binary = self.orca_binary()

        def flags():
            inbox = self.reference(
                str(binary), "orchestration", "inbox", "--json", "--full", "--limit", "1000"
            )
            return {m["id"]: m["read"] for m in inbox["result"]["messages"]}

        if "claude" not in [b["name"] for b in self.bots(binary=binary)]:
            self.unavailable("read E2E requires an Orca bot named claude")
        before = flags()
        rows = json.loads(self.cli("read", "--format", "json", "orca:claude"))
        limited = json.loads(self.cli("read", "--format", "json", "--limit", "3", "orca:claude"))
        after = flags()
        self.assertTrue(rows and limited, "expected mail for orca:claude")
        self.assertLessEqual(len(limited), 3)
        for row in rows + limited:
            self.assertEqual(set(row), READ_SCHEMA_KEYS)
            self.assertIs(row["structured"], True)
            mid = row["id"]
            self.assertTrue(mid in before and mid in after, "message outside comparison window")
            self.assertEqual(before[mid], after[mid], "read flag changed during observation")

    @unittest.skipUnless(platform.system() == "Linux", "not Linux")
    def test_linux_launch_routes(self):
        for stale in (False, True):
            with self.subTest(stale=stale), tempfile.TemporaryDirectory() as directory:
                self.check_appimage_route(Path(directory), stale_shim=stale)

    def test_direct_bot_reference(self):
        bots = self.bots()
        rows = json.loads(
            self.cli("--source", "orca", "--format", "json", env=self.discovery_env())
        )
        self.assertCountEqual(
            [(r["session"], r["agent"], r["status"] == "paused") for r in rows],
            [(b["name"], b["agent"], b["paused"]) for b in bots],
        )
        self.assertTrue(
            all(
                r["status"] in {"paused", "idle", "working", "blocked", "unknown", "stopped"}
                for r in rows
            )
        )

    def test_reference_herdr(self):
        snap = self.snapshot()
        labels = {
            w["workspace_id"]: w.get("label") or w["workspace_id"] for w in snap["workspaces"]
        }
        rows = json.loads(self.cli("--source", "herdr", "--format", "json"))
        self.assertCountEqual(
            [(r["pane_id"], r["session"]) for r in rows],
            [
                (p["pane_id"], labels.get(p["workspace_id"], p["workspace_id"]))
                for p in snap["panes"]
            ],
        )
        for row in rows:
            pid = row["pane_id"]
            target = "herdr:" + pid
            for address in (target, "herdr:" + row["session"] + "/" + row["pane"]):
                result = self.cli("send", "--dry-run", address, "test preview")
                self.assertIn("(" + pid + ")", result)
            direct = self.command(
                "herdr",
                "pane",
                "read",
                pid,
                "--source",
                "recent",
                "--lines",
                "50",
                "--format",
                "text",
                text=False,
            )
            self.assertEqual(direct.returncode, 0)
            last = direct.stdout.rstrip(b"\n").split(b"\n")[-1].decode(errors="replace")
            records = json.loads(self.cli("read", "--format", "json", target))
            self.assertEqual(len(records), 1)
            self.assertEqual(set(records[0]), READ_SCHEMA_KEYS)
            if last and last in records[0]["body"].split("\n"):
                return
        self.fail("no stable reference line")
