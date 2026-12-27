"""Personal subscription plans work only on the owner's own places (legal requirement B1).

By default the runner signs in with the owner's personal Claude and ChatGPT plans
(`agent.models`). Those may never be used for a customer's place: customers' places run
only through their own agent with our MCP tools (docs/mcp-tools.md). So unless the runner
uses API keys (`AGENT_AUTH=keys`), it claims and works only on the scene ids listed in
`AGENT_PERSONAL_SCENES` (comma-separated, from the environment or modeling.env). Fail
closed: an empty or unset list means it works on nothing.
"""

import os
from uuid import UUID


def personal_auth() -> bool:
    return os.getenv("AGENT_AUTH", "subscription") != "keys"


def personal_scenes() -> frozenset[str]:
    ids = set()
    for raw in os.getenv("AGENT_PERSONAL_SCENES", "").split(","):
        try:
            ids.add(str(UUID(raw.strip())))
        except ValueError:
            continue  # A blank or malformed entry allows nothing.
    return frozenset(ids)


def allowed(scene_id: object) -> bool:
    if not personal_auth():
        return True
    try:
        return str(UUID(str(scene_id))) in personal_scenes()
    except ValueError:
        return False


def refusal(scene_id: object) -> str:
    return (
        f"agent skipped {scene_id}: personal subscription plans run only on the owner's own "
        "places (AGENT_PERSONAL_SCENES); use AGENT_AUTH=keys for anything else"
    )
