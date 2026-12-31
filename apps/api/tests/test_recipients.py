"""Compare first-party source with the reviewed list of network destinations."""

import re
from pathlib import Path


def test_outside_companies() -> None:
    from tests.recipients import destinations, scan

    doc = Path("../../docs/DATA_RECIPIENTS.md").read_text()
    listed = {
        (client, path)
        for client, purpose, files in re.findall(
            r"^\|\s*`([^`]+)`\s*\|([^|]+)\|([^|]+)\|$", doc, re.M
        )
        if purpose.strip()
        for path in re.findall(r"`([^`]+)`", files)
    }
    assert scan(Path("../..")) == listed
    assert {"new.example.net", "sdk:FutureClient"} <= destinations(
        'client = FutureClient("https://new.example.net/path")'
    )
