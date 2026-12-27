import base64
import json
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp.exceptions import ToolError

from agent import tools
from agent.geometry import Frame
from agent.workspace import Workspace


async def test_check_returns_a_bounded_native_image_over_mcp(tmp_path, monkeypatch):
    rng = np.random.default_rng(2026)
    shape = (768, 1024, 3)
    images = {name: rng.integers(0, 256, shape, np.uint8) for name in ("render", "depth", "edges")}
    for i, image in enumerate(images.values()):
        image[:256, :256] = np.eye(3, dtype=np.uint8)[i] * 255
    frame = Frame("train", (0, 0, 0, 0, 0, 0, 1), (800, 800, 512, 384), images["render"])
    worst = [{"x": 960, "y": 704, "depthMm": 10000.0}]
    monkeypatch.setattr(tools, "render", lambda scene, f: (images["render"], None))
    monkeypatch.setattr(tools, "overlays", lambda *args: (images["depth"], images["edges"], worst))
    work = Workspace(tmp_path)
    part = {"pose": list(frame.pose), "size": [1, 1, 1], "color": 0}
    work.write(
        "scene.json",
        json.dumps([{"key": "box", "stage": "big", "name": "box", "parts": [part]}]).encode(),
    )
    studio = tools.Studio(work, "place", {"train": frame}, [], [], [], {}, AsyncMock(), AsyncMock())
    async with (
        tools.endpoint(tools.studio_tools(studio)) as url,
        streamable_http_client(url) as (reader, writer, _),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        for i, view in enumerate(images):
            args = {"ref": "train"} if i == 0 else {"ref": "train", "view": view}
            result = await client.call_tool("check", args)
            assert not result.isError
            assert len(result.model_dump_json().encode()) <= 24_000
            assert result.structuredContent is None
            image, info = result.content
            assert image.type == "image" and image.mimeType == "image/jpeg"
            decoded = cv2.imdecode(
                np.frombuffer(base64.b64decode(image.data), np.uint8), cv2.IMREAD_COLOR
            )
            assert decoded.shape[0] < shape[0]
            assert np.argmax(decoded[8, 8, ::-1]) == i
            meta = json.loads(info.text)
            assert meta["view"] == view and meta["worst"] == worst and meta["size"] == [1024, 768]
        assert (await client.call_tool("check", {"ref": "held"})).isError
        assert (await client.call_tool("check", {"ref": "train", "view": "unknown"})).isError


async def test_compare_describes_panel_order_and_counts_only_delivered_indices():
    data = tools.jpeg(np.zeros((32, 96, 3), np.uint8))
    reviewer, seen = tools.review_tools([data, "not base64"])
    (compare,) = await reviewer.list_tools()
    assert compare.name == "compare"
    assert "held photo | current version | candidate" in compare.description
    for index in (-1, 1, 2):
        with pytest.raises(ToolError):
            await reviewer.call_tool("compare", {"index": index})
    assert not seen
    (image,) = await reviewer.call_tool("compare", {"index": 0})
    assert image.type == "image" and image.data == data
    assert seen == {0}
