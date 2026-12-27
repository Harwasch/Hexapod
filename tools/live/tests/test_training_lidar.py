from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from agent import tools
from agent.evidence import Window
from agent.geometry import Frame
from agent.runner import Job
from agent.workspace import Workspace
from protocol import Packet


async def test_fused_anchor_never_reaches_builder_or_geometry_helpers(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_MODAL_APP", "unused")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    train = Frame(
        "training",
        (0, 0, 0, 0, 0, 0, 1),
        (32, 32, 16, 16),
        np.zeros((32, 32, 3), np.uint8),
        np.full((32, 32), 2000, np.uint16),
        created_at="2026-12-21T00:00:00Z",
    )
    held = replace(train, ref="held", depth=np.full((32, 32), 9000, np.uint16))
    # A refreshed fused anchor can carry a held view's 9 m surface at any timestamp.
    raw = Packet("update", 1, (0, 0, -9, 0, 1, -9, 1, 0, -9), anchor=97, indices=(0, 1, 2))
    room = MagicMock(mesh={("phone", 97): raw})
    room.api = AsyncMock(return_value={"classes": [], "instances": []})
    job = Job(
        room,
        {"scene": {"id": "place"}, "elements": [], "events": []},
        {"lease": {"id": "job", "region": "0,-1"}, "versions": [], "tasks": []},
        Window([train], [held]),
    )
    monkeypatch.setattr(Workspace, "start", AsyncMock())
    extract = MagicMock(return_value=[])
    spatial = MagicMock(return_value=[[]])
    monkeypatch.setattr(tools, "extract", extract)
    monkeypatch.setattr(tools, "spatial", spatial)

    async def ask(role, prompt, mcp):
        result = await mcp.call_tool("see", {"kind": "lidar"})
        chunk = result[1]["chunk"]
        assert chunk["indices"] and set(chunk["values"][2::3]) == {-2}
        assert chunk["ms"] == 1797811200000
        result = await mcp.call_tool("build", {})
        assert result[1]["objects"] == [{"parts": []}]
        assert not (tmp_path / "scene.json").exists()
        for helper in (extract, spatial):
            packets = helper.call_args.args[0]
            assert packets
            for packet in packets:
                assert set(packet.values[2::3]) == {-2}
                Packet.decode(packet.encode())
        return "OK"

    job.models.ask = ask
    await job.run(tmp_path)
