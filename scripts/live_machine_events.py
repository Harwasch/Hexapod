"""When the live machines started, stopped or crashed: time, event, exit code, out of memory.

The Actions log is public, so machine ids, names, addresses and all settings but the size are dropped.

Run: flyctl machine list --app hex-scene-services --json | python3 scripts/live_machine_events.py
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

WORD = re.compile(r"[a-z_-]{1,24}")


def word(value: Any) -> str:
    return value if isinstance(value, str) and WORD.fullmatch(value) else "?"


def summary(machines: list[dict[str, Any]]) -> Iterator[str]:
    for number, machine in enumerate(machines, 1):
        guest = (machine.get("config") or {}).get("guest") or {}
        size = f"{word(guest.get('cpu_kind'))} x{int(guest.get('cpus') or 0)}"
        memory = int(guest.get("memory_mb") or 0)
        yield f"machine {number}: {word(machine.get('state'))}, {size}, {memory} MB"
        for event in sorted(machine.get("events") or [], key=lambda e: e.get("timestamp") or 0):
            at = datetime.fromtimestamp((event.get("timestamp") or 0) / 1000, UTC)
            line = f"  {at:%Y-%m-%dT%H:%M:%S} {word(event.get('type'))} {word(event.get('status'))}"
            left = (event.get("request") or {}).get("exit_event") or {}
            if left:
                line += f" exit={int(left.get('exit_code') or 0)}"
                line += f" out_of_memory={bool(left.get('oom_killed'))}"
                line += f" asked={bool(left.get('requested_stop'))}"
            yield line


if __name__ == "__main__":
    for row in summary(json.load(sys.stdin)):
        print(row)
