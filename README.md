# agent-sessions

List Herdr and Rex panes alongside Orca bots—showing agent, status, foreground command, and working directory—and read their output or send messages to panes and Orca bots.

Run the launcher from the repository with Python 3.11 or later. No Python packages are required.

```sh
./agent-sessions
./agent-sessions --source herdr --agents-only
./agent-sessions --source rex --format json
./agent-sessions --source orca
./agent-sessions --no-header --width 100
```

Example output:

```text
SOURCE  SESSION  PANE   AGENT  STATUS   COMMAND          CWD
herdr   my-app   1      agy    idle     agy              ~/work/my-app
rex     demo     shell  -      running  sleep            ~/work/demo
orca    helper   home   codex  idle     Code review      ~/work/helper
```

| Option | Description |
|---|---|
| `--source all\|herdr\|rex\|orca` | Sources to read (`all` queries Herdr, Rex, then Orca). Defaults to `all`. |
| `--format table\|json` | Defaults to a table. JSON also includes pane IDs, focus state, and full paths. |
| `--agents-only` | Show panes with an identified agent and all Orca bots. |
| `--no-header` | Omit the table header. |
| `--width N` | Table width (untruncated when piped). |

Herdr reports the agent’s internal status. Rex reports the status a program publishes with the OSC 7501 Program Status Protocol (`working`, `blocked`, `done`, `idle`; an unrecognized report shows `unknown`). For recognized agents that publish no status, list reads the visible screen: an input prompt indicates `idle`, a visible completed turn at an unfocused prompt indicates `done`, and a recognized permission dialog indicates `blocked`. This screen estimate is a snapshot; Rex does not supply Herdr’s history of which turns the user has seen. Busy, unreadable, and unrecognized agent screens retain `running`. Shells and exited blocks retain `shell` and `dead`.

Each list JSON object contains `source`, `session`, `pane`, `pane_id`, `agent`, `status`, `command`, `cwd`, `focused`, and `specialty`.

Each Orca row represents one bot. SESSION is its name, PANE is `home`, COMMAND is its specialty, and CWD is its home worktree. A paused bot shows `paused`; a home with no agents shows `stopped`. Bots remain visible when their home cannot be read. JSON includes `specialty`, which is null for other sources and for bots without a specialty.

Each Rex row represents one terminal block placed in a window. SESSION is the session label, PANE is the block label (a repeated label within a session gains a `#BLOCK_ID` suffix), and `pane_id` is the full `block:…` ID. COMMAND is the foreground process name plus its script when Rex can read them; Rex never exposes full process arguments. A block is `focused` when it is the active window’s focused block and a real client (not the querying CLI) is attached.

Listing exits with `0` when at least one source can be read, `2` for invalid arguments, or `3` when all requested sources fail. A missing Rex server counts as an empty result; agent-sessions never starts one (`--autostart=false`). With `--source orca` alone, an unreadable bot list produces an empty result and exits silently with `0`. With `--source all`, an unreadable Orca source does not count as a success. If Herdr and Rex also fail, the exit code is `3`.

## Platforms and Orca discovery

Linux is the primary platform. Rex process details come from the Rex server’s block API, so they work wherever the `rex` CLI can reach a server; when a block’s process cannot be read, the row keeps unknown details. Set `REX_SERVER` (or pass `-S` to the CLI yourself) to select a non-default server; agent-sessions inherits the environment.

Set `AGENT_SESSIONS_ORCA` to select a CLI explicitly. It takes precedence over `ORCA_CLI_COMMAND`. Otherwise the launcher checks only these known locations, in order, without searching PATH:

| Platform | Registered shim | Application, in search order |
|---|---|---|
| Linux | `${XDG_CONFIG_HOME:-$HOME/.config}/orca/linux-orca-cli-shim/orca` | `~/.local/opt/orca/orca.AppImage` |
| macOS | `~/.local/bin/orca` (Orca Settings → General → Orca CLI) | `/Applications/Orca.app/Contents/Resources/bin/orca`, `~/Applications/Orca.app/Contents/Resources/bin/orca`, then the legacy paths `/Applications/Orca Desktop.app/Contents/MacOS/orca` and `~/Applications/Orca Desktop.app/Contents/MacOS/orca` (exact lowercase filename required) |

Automatic candidates must resolve to executable regular files owned by the current user or root, without group or other write permission. If the registered shim reports `Orca CLI is unavailable`, the launcher retries that query once with the first eligible application. Listing uses `bot list --json` and `worktree ps --json`, with a 15-second timeout each.

## Read a session

`read` captures terminal output or reads an Orca bot’s messages without marking them read.
Use the same pane addresses as for `send`, including dead blocks. An unprefixed name searches
Herdr and Rex. An Orca bot requires the explicit `orca:` prefix.

```sh
./agent-sessions read herdr:my-app/1
./agent-sessions read --limit 10 rex:demo
./agent-sessions read --format json --limit 2 orca:helper
```

The default table displays a timestamp, message type, participants, optional ID and subject,
and indented body. It strips terminal escapes and control characters from the body except
newlines and tabs. It also removes bidirectional text controls. JSON retains these characters.
Invalid UTF-8 bytes in terminal captures are decoded with the Unicode replacement character (�). The limit ranges from 1 to 1000.
For terminals it counts lines (default 50) after trailing empty lines are removed.
Each capture produces one record, even for an empty pane. For Orca it counts messages
(default 20), returning the most recent matches in chronological order.

A Rex capture holds the block’s scrollback plus its screen; while a full-screen program runs on the alternate screen, it holds only that program’s screen. agent-sessions reads only the tail of the capture through the server’s `format` and `blob_read` block methods, so a large scrollback is never transferred whole.

All sources use the same JSON fields. Use `structured` (or `type`) to tell the two kinds apart:

- `structured: true` — an Orca message. `type` is Orca's message type (`handoff`, `question`,
  `status`, `escalation`, `worker_done`, …) and `from`, `to` and `subject` can be null.
- `structured: false` — raw terminal text from Herdr or Rex. `type` is always
  `terminal-output`, `body` is the captured text as-is, and `id`, `to`, `subject` and
  `thread_id` are null. Interpret it yourself; it carries no message semantics.

These examples show a structured Orca message and a raw terminal capture from two separate reads.

```json
[
  {
    "source": "orca",
    "target": "orca:helper",
    "id": "msg_example",
    "type": "question",
    "structured": true,
    "from": "bot:reviewer",
    "to": "bot:helper",
    "subject": "Test results",
    "body": "Did the tests pass?",
    "timestamp": "2026-01-01T09:00:00Z",
    "thread_id": null
  }
]
```

```json
[
  {
    "source": "rex",
    "target": "rex:demo/shell",
    "id": null,
    "type": "terminal-output",
    "structured": false,
    "from": "rex:demo/shell",
    "to": null,
    "subject": null,
    "body": "Tests passed.\nReady.",
    "timestamp": "2026-01-01T09:01:00Z",
    "thread_id": null
  }
]
```

Orca reads the bot list, all bots’ chat lists, and the latest 1000 messages across mailboxes.
A message matches when either participant is a chat of the requested bot or a run that bot
coordinated. A message identifies the coordinator when its `from_handle` is one of the bot’s
chat handles (`orca_session_id:<chat ID>`), its `to_handle` starts with `dispatch:`, and it has
a `run_id`. Any message type can establish this association. Participants with a
known chat or run appear as `bot:NAME`. Other handles appear verbatim. Mail addressed to a run
whose bot has never dispatched a worker cannot be attributed through that run. Messages older
than the 1000-message inbox window are unavailable. An empty mailbox produces `[]` in JSON.

A missing Rex server is a readable source with zero blocks, so a named Rex read exits with `4`. Unprefixed reads and sends exit with `3` if an installed pane backend fails to return its inventory. Use a `herdr:` or `rex:` prefix to select the backend explicitly.

| Read exit code | Meaning |
|---|---|
| 0 | Read succeeded, including empty results |
| 2 | Invalid arguments |
| 3 | Requested source unavailable, including an unreadable Orca inbox |
| 4 | No matching target |
| 5 | Ambiguous target |
| 6 | Resolved pane could not be captured |

## Send a message

Preview the target and message with `--dry-run`. For panes, `send` follows the message with Enter by default, which can execute a command at a shell prompt. Use `--no-enter` to leave the message unsubmitted.

```sh
./agent-sessions send --dry-run herdr:my-app/1 'How is the build going?'
./agent-sessions send herdr:w1:p1 'How is the build going?'
./agent-sessions send rex:demo echo hello
./agent-sessions send --no-enter rex:demo/shell -- '--help'
./agent-sessions send --dry-run --format json rex:block:01a24447-a2ce-75c8-899a-7dd52f389cd8 'What is next?'
```

```text
Would send to herdr my-app/1 (w1:p1) [agy, idle]
> How is the build going? ⏎
```

Use `herdr:SESSION/PANE` or `herdr:PANE_ID` for Herdr. Use `rex:SESSION` for the session’s active block, `rex:SESSION/PANE` for a named block, or `rex:BLOCK_ID` for a full block ID (`block:` followed by the UUID; short IDs are not accepted). Only name-based targets can omit the source prefix. IDs such as `w1:p1` and `block:…` require it. Ambiguous matches print the candidates to stderr.

Rex receives the exact message text after a `--` separator (`rex send -s SESSION -b BLOCK -- TEXT`), then `rex send-key -s SESSION -b BLOCK enter` for Enter; nothing is escaped or reinterpreted. A block whose program has exited (`dead`) can be read but not sent to.

After sending, the CLI polls for confirmation without resending. Orca checks the acknowledged message ID, content and recipient against inbox records. For Herdr and Rex, the CLI captures the initial screen before sending any input. If that capture fails, it exits with code `6` and reports that nothing was sent. A new submitted transcript entry and fresh prompt, a returned shell prompt after the command, or a second terminal echo can confirm submission. With `--no-enter`, the check confirms visible staged text. A menu that immediately consumes a shortcut such as `y` can leave its delivery unconfirmed. A draft left in the composer, unreadable output, or an unsupported screen can result in exit `6` with `未確認`. Check the pane or mailbox before retrying. Dry runs only preview the target.

A confirmed send returns a delivery receipt. Choose `--format text` (the default) or `--format json`. List and read offer tables for collections. Passing `--format table` to send exits with `2`. A JSON receipt contains `sent`, `dry_run`, `enter`, `target`, and `message`. The resolved `target` is a list-format JSON object. Candidate suggestions for a missing or ambiguous pane include its name and the full ID-based address.

Message arguments are joined with one space. Put `--` before a message starting with a hyphen. Messages must contain non-whitespace text and may contain up to 4096 characters. Tabs, newlines and other control characters are rejected.

| Send exit code | Meaning |
|---|---|
| 0 | Sent or previewed |
| 2 | Invalid arguments or message |
| 3 | Source unavailable or inventory incomplete for an unprefixed target |
| 4 | Target missing or dead block |
| 5 | Ambiguous target |
| 6 | Sender terminal setup failed, or delivery could not be confirmed |

### Send to an Orca bot

Preview the exact bot and body with `./agent-sessions send --dry-run orca:helper 'How is the build going?'`. Remove `--dry-run` to deliver one message. The default type is `question`; select `--orca-type handoff` to assign work or `--orca-type status` for an update. Set `--subject 'Build check'` to override the default subject, `agent-sessions: ` followed by the first 60 message characters and an ellipsis (…) if truncated. These two options require an explicit Orca target. Orca receipts always have `enter: false`; `--no-enter` has no effect. The target contains the bot-list metadata available at preview or send time. Read replies with `./agent-sessions read orca:helper`.

Run from inside an Orca agent session or Orca terminal (`ORCA_AGENT_SESSION_ID` or `ORCA_TERMINAL_HANDLE` is set), agent-sessions sends as that session: Orca refuses a different sender there, no terminal is created, and replies come back to that session. Orca also refuses a message to the session's own chat (exit `6`). An older structured session with only the Orca session marker also uses native sender resolution. If Orca cannot identify the caller, delivery fails with exit `6`. From a plain shell, the first delivery creates a dedicated Orca terminal; later deliveries reuse its saved handle after checking the terminal list. A missing or orphaned handle requires a new terminal. Dry-run checks the bot list only. Use `./agent-sessions orca-terminal status` to inspect the saved handle and `./agent-sessions orca-terminal close` to close its tab and remove its state. The private state file is `${XDG_STATE_HOME:-~/.local/state}/agent-sessions/orca-sender.json` (0600 in a 0700 directory). Keep the same state home and Orca CLI for this sender. Concurrent deliveries and close share a lock. If delivery is unconfirmed, check the mailbox before considering another send. A reply to a message sent from the dedicated terminal is addressed to that terminal, so keep it open until replies arrive; `orca-terminal close` makes later replies to it undeliverable.

## Skills

The [agent-sessions-supervisor skill](skills/agent-sessions-supervisor/SKILL.md) guides an agent through listing workers, reading their output, and deciding when to follow up. To install it, copy the entire `skills/agent-sessions-supervisor` directory into your agent’s skills directory, such as `~/.codex/skills/` or `~/.claude/skills/`. The skill's examples call `./agent-sessions`, so run them from the agent-sessions checkout (or replace that path with where you keep it).

The [review-fix-loop skill](skills/review-fix-loop/SKILL.md) runs a mutual review-and-fix loop between you and another agent until an agreed stop condition holds, using agent-sessions to talk to the other agent. Install it the same way.

## Tests

Run these commands from the repository root:

```sh
python3 -m unittest discover -s tests
./run-e2e-tests.sh
E2E_REQUIRE_ALL=1 ./run-e2e-tests.sh
```

The live suite requires Herdr with at least one pane, the `rex` CLI, and a running Orca installation whose application binary at a known location can list at least one bot. The macOS bundle discovery test checks that the bundled CLI runs `bot list --json` once. An empty list completes that check successfully. A nonempty list must be followed by one `worktree ps --json` query. The independent live suite also exercises the Linux shim and AppImage paths. The read tests require a Herdr pane with output and a `claude` bot with inbox messages. They compare the read flag for each returned message before and after the read. Missing prerequisites skip the affected tests. Strict mode fails on missing prerequisites and allows skips for scenarios specific to another OS.

With `E2E_ORCA_SEND_TO` unset the suite only previews Orca messages. The optional delivery test sends one message to the explicitly named bot, checks the inbox, and closes its dedicated terminal when run from a plain shell. In an Orca session the test uses its native caller identity. Strict mode also skips this test without opt-in. Live Herdr tests read or preview only.

Every live Rex test that creates sessions or sends input runs against a disposable Rex server on a private Unix socket under a temporary directory (`REX_SERVER=unix://…`), started with `rex server run --listen … --restore=false` and terminated by PID. The default Rex server and its live sessions are never modified, and the suite never runs `rex server stop`. Read-only live checks (list, read, dry-run previews) may use the default server.
