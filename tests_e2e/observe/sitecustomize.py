"""Test-only: record the CLI's subprocess launches so tests can prove routes ran."""
import json
import os
import sys

_log = os.environ.pop("AGENT_SESSIONS_E2E_EXEC_LOG", None)


def _record(event, args):
    if event == "subprocess.Popen":
        executable, argv, _, _ = args
        record = ["launch", os.fsdecode(executable), argv]
    else:
        return
    with open(_log, "a", encoding="utf-8") as handle:
        print(json.dumps(record), file=handle)


if _log:
    sys.addaudithook(_record)
