"""The API's recent requests as time, method, route and status, and nothing else.

The Actions log is public, so a line is printed only when it parses as a request, ids are
masked, and query strings, addresses, messages and tracebacks are dropped.

Run: flyctl logs --app twin-api --no-tail | python3 scripts/api_requests.py
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

TIME = re.compile(r"\b\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
REQUEST = re.compile(
    r"\b(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS) (/[^\s?\"\\]*)\S*"
    r" HTTP/[\d.]+\W{1,4}(\d{3})\b"
)
CONTRACT = Path(__file__).resolve().parents[1] / "packages/contracts/openapi.json"


def route_words() -> frozenset[str]:
    """The fixed segments of the published routes; anything else is an id or a place's name."""
    paths = json.loads(CONTRACT.read_text())["paths"]
    return frozenset(s for path in paths for s in path.split("/") if "{" not in s)


def summary(lines: Iterable[str]) -> Iterator[str]:
    words = route_words()
    for line in lines:
        time, request = TIME.search(line), REQUEST.search(line)
        if not time or not request:
            continue
        method, path, status = request.groups()
        route = "/".join(s if s in words else "*" for s in path.split("/"))
        yield f"{time[0]} {method} {route} {status}"


if __name__ == "__main__":
    for row in summary(sys.stdin):
        print(row)
