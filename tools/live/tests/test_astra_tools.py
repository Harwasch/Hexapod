import json

from agent.models import codex


def test_astra_only_needs_the_private_scene_server():
    url = "http://127.0.0.1:12345/review"
    args = codex(url)
    disabled = {args[i + 1] for i, arg in enumerate(args) if arg == "--disable"}
    assert {
        "computer_use",
        "browser_use",
        "browser_use_external",
        "browser_use_full_cdp_access",
        "in_app_browser",
        "in_app_local_automation",
        "code_mode",
        "view_image",
        "image_generation",
        "shell_tool",
        "unified_exec",
        "apps",
        "plugins",
        "multi_agent",
        "multi_agent_v2",
        "mcp_connection_sharing",
        "hooks",
        "goals",
        "sleep_tool",
    } <= disabled
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert {"--ephemeral", "--ignore-user-config", "--ignore-rules"} <= set(args)
    assert "--enable" not in args
    settings = [args[i + 1] for i, arg in enumerate(args) if arg == "-c"]
    assert 'approval_policy="never"' in settings
    assert "agents.max_depth=0" in settings
    assert "agents.max_threads=1" in settings
    assert 'web_search="disabled"' in settings
    assert "mcp_servers.scene.url=" + json.dumps(url) in settings
    assert "mcp_servers.scene.required=true" in settings
    assert all(s.startswith("mcp_servers.scene.") for s in settings if s.startswith("mcp_servers."))


async def test_astra_rejects_native_actions_even_if_the_cli_keeps_a_tool_enabled(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import pytest

    from agent import models
    from agent.workspace import Blocked

    @asynccontextmanager
    async def endpoint(_):
        yield "http://127.0.0.1:12345/review"

    monkeypatch.setattr(models, "endpoint", endpoint)
    for action in (
        {"type": "command_execution"},
        {"type": "file_change"},
        {"type": "collab_tool_call"},
        {"type": "web_search"},
        {"type": "mcp_tool_call", "server": "other"},
        {"type": "mcp_tool_call", "server": "scene"},
    ):
        proc = MagicMock(returncode=0, wait=AsyncMock(return_value=0))
        proc.stdin.drain = AsyncMock()
        proc.stdout = asyncio.StreamReader()
        for event in (
            {"type": "item.started", "item": action},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "APPROVE"}},
        ):
            proc.stdout.feed_data(json.dumps(event).encode() + b"\n")
        proc.stdout.feed_eof()
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
        result = models.Models().ask("astra", "review", MagicMock())
        if action.get("server") == "scene":
            assert await result == "APPROVE"
        else:
            with pytest.raises(Blocked, match="unexpected tool"):
                await result


async def test_installed_astra_cli_can_still_receive_review_images(monkeypatch, tmp_path):
    """Exercise the tool transport on 0.177.3 with an isolated home and a loopback model."""
    import asyncio
    import shutil

    import numpy as np
    import pytest
    from aiohttp import web

    from agent import models
    from agent.tools import review_tools
    from agent.vision import jpeg

    if not shutil.which("codex"):
        pytest.skip("Codex CLI unavailable")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_AUTH", "subscription")
    received_image = False
    available = set()

    async def respond(request):
        nonlocal received_image
        body = await request.json()
        last = body["input"][-1]
        if last["type"] == "custom_tool_call_output":
            for part in last["output"]:
                if isinstance(part, dict) and part.get("text", "").startswith("["):
                    available.update(json.loads(part["text"]))
            received_image = any(
                isinstance(part, dict) and part["type"] == "input_image" for part in last["output"]
            )
            item = {
                "id": "answer",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "APPROVE"}],
            }
        else:
            item = {
                "id": "compare",
                "type": "custom_tool_call",
                "namespace": "functions",
                "name": "exec",
                "input": (
                    "text(ALL_TOOLS.map(t=>t.name));"
                    "image((await tools.mcp__scene__compare({index:0})).content[0])"
                ),
                "call_id": "review",
            }
        events = [
            {"type": "response.created", "response": {"id": "local", "status": "in_progress"}},
            {"type": "response.output_item.done", "item": item, "output_index": 0},
            {
                "type": "response.completed",
                "response": {"id": "local", "status": "completed", "output": [item]},
            },
        ]
        return web.Response(
            text="".join("data: " + json.dumps(event) + "\n\n" for event in events),
            content_type="text/event-stream",
        )

    app = web.Application()
    app.router.add_post("/v1/responses", respond)
    server = web.AppRunner(app, access_log=None)
    await server.setup()
    try:
        await web.TCPSite(server, "127.0.0.1", 0).start()
        port = server.addresses[0][1]

        def local(url):
            settings = [
                'model_provider="local_test"',
                'model_providers.local_test.name="offline"',
                f'model_providers.local_test.base_url="http://127.0.0.1:{port}/v1"',
                'model_providers.local_test.wire_api="responses"',
                "model_providers.local_test.requires_openai_auth=false",
                "model_providers.local_test.supports_websockets=false",
            ]
            return [*codex(url)[:-1], *(a for setting in settings for a in ("-c", setting)), "-"]

        monkeypatch.setattr(models, "codex", local)
        review, seen = review_tools([jpeg(np.zeros((64, 64, 3), np.uint8))])
        async with asyncio.timeout(20):
            assert await models.Models().ask("astra", "Review", review) == "APPROVE"
        assert seen == {0} and received_image
        assert {t for t in available if t.startswith("mcp__")} == {"mcp__scene__compare"}
        assert available.isdisjoint(
            {"exec_command", "write_stdin", "view_image", "image_generation"}
        )
        assert not any(
            t.startswith(("browser_", "computer_", "image_gen__", "web__")) for t in available
        )
    finally:
        await server.cleanup()
