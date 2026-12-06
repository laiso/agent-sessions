import json
import unicodedata

from . import observe, read, rex
from .model import Session, SourceError
from .render import cell
from .runner import Runner, output
from .target import address


def message_text(words: list[str]) -> str:
    text = " ".join(words)
    if not text.strip():
        raise ValueError("message is empty")
    if len(text) > 4096:
        raise ValueError("message exceeds 4096 characters")
    if "\t" in text:
        # A tab reaches the pane as the Tab key (shell completion), not as literal text.
        raise ValueError("message contains a tab; use spaces instead")
    if any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
        raise ValueError("message contains a control character or line break")
    return text


def send_input(target: Session, message: str, enter: bool, runner: Runner) -> None:
    pid = target.pane_id
    if target.source == "rex":
        if not rex.BLOCK_ID.fullmatch(pid):
            raise SourceError("missing or invalid rex block identity")
        scope = rex._scope(getattr(target, "session_id", ""), pid)
        output(runner, rex.argv("send", *scope, "--", message))
        if enter:
            try:
                output(runner, rex.argv("send-key", *scope, "enter"))
            except SourceError as exc:
                raise SourceError(f"text sent, Enter failed: {exc}") from exc
        return

    text_cmd = ["herdr", "pane", "send-text", pid]
    # Herdr removes its global session/remote switches even after the pane ID.
    # Its send-text handler would send an inserted "--" literally.
    if message.partition("=")[0] in ("--session", "--remote", "--remote-keybindings"):
        output(runner, [*text_cmd, "-"])
        try:
            output(runner, [*text_cmd, message[1:]])
        except SourceError as exc:
            raise SourceError(f"leading '-' sent, remaining text failed: {exc}") from exc
    else:
        output(runner, [*text_cmd, message])
    if enter:
        try:
            output(runner, ["herdr", "pane", "send-keys", pid, "enter"])
        except SourceError as exc:
            raise SourceError(f"text sent, Enter failed: {exc}") from exc


def transmit(target: Session, message: str, enter: bool, runner: Runner) -> None:
    def screen():
        return read.clean(read.terminal_text(target, 100, runner, visible=True))

    try:
        before = screen()
    except SourceError as exc:
        raise SourceError(f"nothing sent: could not read initial pane: {exc}") from exc
    send_input(target, message, enter, runner)
    check = observe.submitted if enter else observe.staged
    if not observe.observed(lambda: check(before, screen(), message)):
        raise SourceError("pane did not confirm submission" if enter else "pane did not confirm staged text")


def result(target: Session, message: str, enter: bool, dry_run: bool, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(dict(sent=not dry_run, dry_run=dry_run, enter=enter,
                               target=target.record(), message=message), ensure_ascii=False, indent=2)
    action = "Would send to" if dry_run else "Sent to"
    state = ", ".join(filter(None, (target.agent, target.status)))
    destination = target.session if target.source == "orca" else address(target)
    heading = cell(f"{action} {target.source} {destination} ({target.pane_id}) [{state}]")
    return f"{heading}\n> {message}" + (" ⏎" if enter else "")
