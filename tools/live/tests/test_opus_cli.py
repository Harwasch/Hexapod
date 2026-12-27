"""The builder's model must be one its own Claude Code copy knows, or costs are guesses."""

import io
import json
import sys
from pathlib import Path

import claude_agent_sdk
import pytest

from agent import opus
from agent.models import OPUS


async def test_builder_uses_the_sdks_own_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    async def query(*, prompt, options):
        seen.append(options)
        return
        yield

    request = {"prompt": "x", "url": "http://localhost", "turns": 1, "budget": 1, "model": OPUS}
    monkeypatch.setattr(opus, "query", query)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))
    await opus.main()
    assert seen[0].model == OPUS
    # No path: the SDK picks its bundled copy, which the lockfile pins.
    assert seen[0].cli_path is None


def test_bundled_claude_knows_the_model() -> None:
    cli = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    if not cli.exists():
        pytest.skip("this platform's SDK wheel has no bundled Claude Code")
    assert OPUS.encode() in cli.read_bytes()
