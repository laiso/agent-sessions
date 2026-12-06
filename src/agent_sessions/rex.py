import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .model import RexSession, Session, SourceError
from .runner import Runner, output

AGENTS = {"claude", "codex", "gemini", "agy", "qwen", "opencode", "aider", "cursor-agent",
          "copilot", "kimi", "pi"}
APP_AGENTS = {"antigravity": "agy", "claude-code": "claude", "qwen-code": "qwen"}
SHELLS = {"bash", "zsh", "fish", "sh", "dash", "nu"}
TERMINAL_CREATOR = "com.superlogical.terminal"
BLOCK_ID = re.compile(r"block:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
NO_SERVER = (r"(?:Error: )?(?:REX_SERVER: )?no Rex server is running at .+, "
             r"and autostart is disabled")
# The server caps one format/blob_read reply at 960 KiB of JSON-encoded content.
MAX_BYTES = 983040
STATES = ("working", "blocked", "done", "idle")


def argv(*args: str) -> list[str]:
    # A missing server is an empty source, never a side effect: do not autostart.
    return ["rex", "--autostart=false", *args]


def call(runner: Runner, *args: str) -> dict:
    try:
        reply = json.loads(output(runner, argv(*args)))
    except ValueError as exc:
        raise SourceError("invalid rex JSON response") from exc
    if not isinstance(reply, dict):
        raise SourceError("invalid rex JSON response")
    return reply


def _scope(session_id: str, block_id: str) -> tuple[str, ...]:
    return ("-s", session_id, "-b", block_id) if session_id else ("-b", block_id)


def _status_root(status: dict) -> dict | None:
    records = status.get("records")
    if not isinstance(records, list):
        return None
    records = [r for r in records if isinstance(r, dict)]
    if not records:
        return None
    return next((r for r in records if not r.get("id")), records[0])


def agent_name(process: dict, status: dict | None = None) -> str | None:
    foreground = process.get("foreground")
    if isinstance(foreground, dict):
        for key in ("argv0", "invoked_path", "name", "script"):
            value = foreground.get(key)
            if isinstance(value, str) and value:
                base = Path(value.lstrip("-")).name
                if base in AGENTS:
                    return base
                if base in APP_AGENTS:
                    return APP_AGENTS[base]
    root = _status_root(status or {})
    if root:
        for key in ("effective_app", "app"):
            app = root.get(key)
            if isinstance(app, str) and app:
                if app in AGENTS:
                    return app
                if app in APP_AGENTS:
                    return APP_AGENTS[app]
    return None


def block_details(runner: Runner, session_id: str, block_id: str) -> tuple[dict, dict]:
    scope = _scope(session_id, block_id)
    try:
        process = call(runner, "block", "call", *scope, "process")
    except SourceError:
        process = {}
    try:
        status = call(runner, "block", "call", *scope, "program_status")
    except SourceError:
        status = {}
    return process, status


def reported_state(status: dict) -> str | None:
    root = _status_root(status)
    if root is None:
        return None
    state = root.get("state")
    return state if state in STATES else "unknown"


def session_rows(runner: Runner, entry: dict) -> list[Session]:
    session_id = entry["session_id"]
    try:
        view = call(runner, "session", "inspect", session_id, "--json")
    except SourceError as exc:
        # A session destroyed since the listing is gone, not a source failure.
        if "not found" in str(exc):
            return []
        raise
    label = view.get("label") or entry.get("label") or session_id
    windows = view.get("windows") or []
    active_window = next((w for w in windows if isinstance(w, dict)
                          and w.get("window_id") == view.get("active_window_id")), {})
    focused_block = active_window.get("focused_block_id")
    clients = view.get("clients") or []
    # The inspecting CLI itself connects briefly; only a live non-CLI client marks focus.
    attached = any(isinstance(c, dict) and c.get("connection_state") != "disconnected"
                   and isinstance(c.get("info"), dict)
                   and c["info"].get("kind") != "cli" for c in clients)

    blocks = []
    for window in windows:
        if not isinstance(window, dict):
            continue
        for layer in window.get("layers") or []:
            if not isinstance(layer, dict):
                continue
            for block in layer.get("blocks") or []:
                if (isinstance(block, dict) and block.get("block_id")
                        and block.get("creator_name") == TERMINAL_CREATOR):
                    blocks.append(block)

    rows = []
    seen = set()
    with ThreadPoolExecutor(max_workers=8) as pool:
        for block, (process, status) in zip(blocks, pool.map(
                lambda b: block_details(runner, session_id, b["block_id"]), blocks)):
            block_id = block["block_id"]
            name = block.get("label") or block_id
            if name in seen:
                name = f"{name}#{block_id}"
            seen.add(name)
            foreground = process.get("foreground")
            foreground = foreground if isinstance(foreground, dict) else {}
            child = process.get("child")
            child = child if isinstance(child, dict) else {}
            agent = agent_name(process, status)
            reported = reported_state(status)
            exe = Path(str(foreground.get("argv0") or foreground.get("name") or "").lstrip("-")).name
            if process.get("last_exit") is not None:
                state = "dead"
            elif reported:
                # OSC 7501 reports are authoritative for any program.
                state = reported
            elif agent:
                state = "running"  # estimated from the screen by observe
            elif exe in SHELLS:
                state = "shell"
            else:
                state = "running"
            command = " ".join(part for part in (foreground.get("argv0")
                               or foreground.get("name"), foreground.get("script"))
                               if isinstance(part, str) and part) or None
            cwd = next((value for value in (foreground.get("cwd"), child.get("cwd"),
                        process.get("home")) if isinstance(value, str) and value), None)
            is_active = block_id == focused_block
            rows.append(RexSession("rex", label, name, block_id, agent, state,
                                   command, cwd, attached and is_active, is_active, session_id))
    return rows


def collect(runner: Runner) -> list[Session]:
    raw = output(runner, argv("ls", "--json", "--short=false"), empty_errors=NO_SERVER)
    if not raw:
        return []
    try:
        reply = json.loads(raw)
    except ValueError as exc:
        raise SourceError("invalid rex session list") from exc
    if not isinstance(reply, dict):
        raise SourceError("invalid rex session list")
    entries = reply.get("sessions") or []
    if not isinstance(entries, list) or not all(
            isinstance(e, dict) and isinstance(e.get("session_id"), str) and e["session_id"]
            for e in entries):
        raise SourceError("invalid rex session list")
    sessions = []
    for entry in entries:
        sessions.extend(session_rows(runner, entry))
    return sessions


def block_title(runner: Runner, block_id: str, session_id: str = "") -> str:
    try:
        reply = call(runner, "block", "call", *_scope(session_id, block_id), "title")
    except SourceError:
        return ""
    title = reply.get("title")
    return title if isinstance(title, str) else ""


def capture_text(runner: Runner, block_id: str, limit: int, session_id: str = "") -> str:
    """The tail of a block's text: scrollback plus screen, or the alternate screen."""
    if not BLOCK_ID.fullmatch(block_id):
        raise SourceError("missing or invalid rex block identity")
    scope = _scope(session_id, block_id)
    head = call(runner, "block", "call", *scope, "format",
                json.dumps({"format": "text", "unwrap": True, "max_bytes": 1}))
    content = head.get("content")
    if not isinstance(content, str):
        raise SourceError("invalid rex capture response")
    if "id" not in head:
        return content
    total = head.get("total")
    if not isinstance(total, int) or total < 0:
        raise SourceError("invalid rex capture response")
    # Read only the tail: a terminal can hold about 64 MiB of scrollback.
    nbytes = min(MAX_BYTES, max(4096, limit * 1024))
    offset = max(0, total - nbytes)
    parts = []
    while offset < total:
        part = call(runner, "block", "call", *scope, "blob_read",
                    json.dumps({"id": head["id"], "offset": offset, "max_bytes": nbytes}))
        data = part.get("data")
        if not isinstance(data, str) or (not data and part.get("eof") is not True):
            raise SourceError("invalid rex capture response")
        parts.append(data)
        offset += len(data.encode())
        if part.get("eof") is True:
            break
    tail = "".join(parts)
    if total > nbytes:
        tail = tail.partition("\n")[2]  # the first line of the tail is partial
    return tail
