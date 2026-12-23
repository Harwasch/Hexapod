"""Fresh subscription contexts. Native filesystem tools are disabled in both host clients."""

import asyncio
import json
import os
import signal
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from agent.tools import endpoint
from agent.workspace import Blocked

OPUS = "claude-opus-5-5"
ASTRA = "gpt-6.3-astra"


def environment(author: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    if os.getenv("AGENT_AUTH", "subscription") == "keys":
        name = "ANTHROPIC_API_KEY" if author == "opus" else "CODEX_API_KEY"
        if not os.getenv(name):
            raise Blocked("missing API key")
        env[name] = os.environ[name]
    return env


def codex(url: str) -> list[str]:
    # Astra on 0.177.3 needs code_mode_host to dispatch even mcp__scene__compare.
    # Its JS transport has no shell_tool. Only the builder's MCP server offers
    # a shell, and that shell runs inside the job namespace.
    disabled = (
        "shell_tool",
        "shell_snapshot",
        "unified_exec",
        "unified_exec_tty",
        "code_mode",
        "computer_use",
        "browser_use",
        "browser_use_external",
        "browser_use_full_cdp_access",
        "browser_annotation_api",
        "in_app_browser",
        "in_app_local_automation",
        "view_image",
        "image_generation",
        "apps",
        "plugins",
        "remote_plugin",
        "plugin_sharing",
        "hooks",
        "mcp_connection_sharing",
        "skill_mcp_dependency_install",
        "multi_agent",
        "multi_agent_v2",
        "goals",
        "sleep_tool",
        "pets",
        "pets_creation",
        "tool_suggest",
        "model_catalog_lookup",
        "workspace_dependencies",
    )
    return [
        "codex",
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--model",
        ASTRA,
        "--json",
        *(arg for flag in disabled for arg in ("--disable", flag)),
        "-c",
        'approval_policy="never"',
        "-c",
        "agents.max_depth=0",
        "-c",
        "agents.max_threads=1",
        "-c",
        'web_search="disabled"',
        "-c",
        "mcp_servers.scene.url=" + json.dumps(url),
        "-c",
        'mcp_servers.scene.default_tools_approval_mode="approve"',
        "-c",
        "mcp_servers.scene.required=true",
        "-",
    ]


@dataclass
class Models:
    # The build shares turns with its first review. Touches give Codex a separate
    # completed-item limit so it cannot consume the Opus review allowance.
    turns: int = 48
    opus_budget: float = 3.0
    items: int | None = None

    async def ask(self, author: str, prompt: str, mcp: FastMCP) -> str:
        remaining = self.turns
        if author == "astra" and self.items is not None:
            remaining = self.items
        if remaining <= 0 or self.opus_budget <= 0:
            raise Blocked("model budget")
        async with endpoint(mcp) as url:
            with tempfile.TemporaryDirectory() as clean:
                if author == "opus":
                    args = [sys.executable, str(Path(__file__).with_name("opus.py"))]
                    payload = json.dumps(
                        {
                            "prompt": prompt,
                            "url": url,
                            "turns": self.turns,
                            "budget": self.opus_budget,
                            "model": OPUS,
                        }
                    )
                else:
                    args = codex(url)
                    payload = prompt
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    cwd=clean,
                    env=environment(author),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    start_new_session=True,
                    limit=8 * 1024 * 1024,
                )
                assert proc.stdin and proc.stdout
                answer = None
                try:
                    proc.stdin.write(payload.encode())
                    await proc.stdin.drain()
                    proc.stdin.close()
                    async for raw in proc.stdout:
                        event = json.loads(raw)
                        if author == "astra" and event.get("type") in {
                            "item.started",
                            "item.updated",
                            "item.completed",
                        }:
                            # A CLI may ignore a feature flag. Discard the entire
                            # response if it reports a tool outside this context.
                            item = event["item"]
                            if item["type"] not in {
                                "reasoning",
                                "agent_message",
                                "todo_list",
                                "error",
                            } and not (
                                item["type"] == "mcp_tool_call" and item.get("server") == "scene"
                            ):
                                raise Blocked("unexpected tool")
                        if event.get("type") in {"error", "turn.failed"} or event.get("blocked"):
                            quota = any(
                                key in raw.lower()
                                for key in (
                                    b"429",
                                    b"rate limit",
                                    b"usage limit",
                                    b"quota",
                                    b"rate_limit",
                                )
                            )
                            raise Blocked("quota" if quota else "model unavailable")
                        if author == "opus" and event.get("type") == "result":
                            self.opus_budget -= event["cost"]
                            self.turns -= event["turns"]
                            answer = event["answer"]
                            print(
                                json.dumps(
                                    {
                                        "event": "model",
                                        "author": author,
                                        "costUsd": event["cost"],
                                        "turns": event["turns"],
                                        "answer": answer[:400],
                                    }
                                ),
                                flush=True,
                            )
                        elif author == "astra" and event.get("type") == "item.completed":
                            if self.items is None:
                                self.turns -= 1
                            else:
                                self.items -= 1
                                if self.items < 0:
                                    raise Blocked("model budget")
                            item = event["item"]
                            if item["type"] == "agent_message":
                                answer = item["text"]
                        if self.turns < 0 or self.opus_budget < 0:
                            raise Blocked("model budget")
                    if await proc.wait() or answer is None:
                        raise Blocked("model unavailable")
                    return answer.strip()
                finally:
                    if proc.returncode is None:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        await proc.wait()
