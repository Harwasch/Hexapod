"""SDK subprocess with an allowlisted environment. Only a terminal result leaves it."""

import asyncio
import json
import shutil
import sys

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query


async def main() -> None:
    args = json.load(sys.stdin)
    options = ClaudeAgentOptions(
        cli_path=shutil.which("claude"),
        model=args["model"],
        max_turns=args["turns"],
        max_budget_usd=args["budget"],
        tools=[],
        allowed_tools=["mcp__scene__*"],
        mcp_servers={"scene": {"type": "http", "url": args["url"]}},
        strict_mcp_config=True,
        permission_mode="dontAsk",
        setting_sources=[],
        extra_args={"no-session-persistence": None},
    )
    async for msg in query(prompt=args["prompt"], options=options):
        if isinstance(msg, ResultMessage):
            if msg.is_error or msg.subtype != "success" or msg.total_cost_usd is None:
                quota = msg.api_error_status == 429 or "limit" in str(msg.result).lower()
                print(json.dumps({"blocked": "quota" if quota else "model"}))
            else:
                print(
                    json.dumps(
                        {
                            "type": "result",
                            "answer": msg.result or "",
                            "cost": msg.total_cost_usd,
                            "turns": msg.num_turns,
                        }
                    )
                )
            return


if __name__ == "__main__":
    asyncio.run(main())
