"""The API's judge call end to end: stored keyframe bytes in, measurements and pictures out."""

import io
import struct
from typing import Any

import numpy as np
import pytest
from PIL import Image

from agent import place_judge
from agent.judge import evaluate
from agent.rendering import geometry

RED, BLUE = 0xC02020, 0x2020C0


def keyframe(ref: str, x: float = 0.0, color: tuple[int, int, int] = (192, 32, 32)) -> dict:
    """A camera at the origin side looking down -Z at a wall 2 m away that fills the view."""
    depth = np.full((12, 16), 2000, "<u2")
    out = io.BytesIO()
    Image.new("RGB", (160, 120), color).save(out, "JPEG", quality=95)
    head = struct.pack("<4sHH4f", b"T2KF", 16, 12, 0.8, 1.0667, 0.5, 0.5)
    return {
        "id": ref,
        "pose": [x, 0, 0, 0, 0, 0, 1],
        "pixels": head + depth.tobytes() + out.getvalue(),
    }


def wall(color: int = RED, z: float = -2.05, **extra: Any) -> dict[str, Any]:
    pose = [0, 0, z, 0, 0, 0, 1]
    part = {"pose": pose, "size": [8, 8, 0.1], "color": color}
    return {"key": "wall", "parts": [part], **extra}


def distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def run(old: list[dict], new: list[dict], held: list[dict] | None = None) -> dict[str, Any]:
    held = held or [keyframe(f"h{i}", i / 10) for i in range(4)]
    return place_judge.judge({"train": [], "held": held, "old": old, "new": new}, distance)


def test_a_better_model_measures_better_and_answers_in_order() -> None:
    result = run([wall(BLUE)], [wall(RED)])
    assert [row["ref"] for row in result["samples"]] == ["h0", "h1", "h2", "h3"]
    assert result["score"]["psnr"] > result["before"]["psnr"] + 5
    assert result["score"]["depthMm"] < 5
    assert len(result["renders"]) == len(result["overlays"]) == place_judge.WORST
    assert all(r["photo"][:3] == r["render"][:3] == b"\xff\xd8\xff" for r in result["renders"])
    for region in result["regions"]:
        low, high = np.array(region["bounds"][:3]), np.array(region["bounds"][3:])
        assert (low <= high).all() and low[2] == pytest.approx(-2, abs=0.01)


def test_the_owners_edits_are_what_is_measured() -> None:
    as_seen = run([wall()], [wall()])["score"]
    # Built half a metre too far and moved back by the owner.
    moved = wall(z=-2.55, offset=[0, 0, 0.5, 0, 0, 0, 1])
    assert run([moved], [moved])["score"]["depthMm"] == pytest.approx(as_seen["depthMm"], abs=1)
    front = {**wall(BLUE, z=-1.05), "key": "front", "hidden": True}
    assert run([wall(), front], [wall()])["before"] == as_seen


def test_an_offset_turns_about_the_place_origin() -> None:
    half = 0.5**0.5
    turned = geometry([wall(offset=[1, 0, 0, 0, half, 0, half])])[-1]
    # A quarter turn about +Y takes -Z to -X, then 1 m along X.
    assert turned.vertices[:, 0].mean() == pytest.approx(-2.05 + 1, abs=1e-6)


def test_an_empty_proposal_does_not_draw_the_held_photo_for_the_builder() -> None:
    hidden = wall(hidden=True)
    result = run([wall()], [hidden])
    for overlay in result["overlays"]:
        with Image.open(io.BytesIO(overlay)) as image:
            assert (image.format, image.mode, image.size) == ("PNG", "L", place_judge.CELLS)
            assert len(set(image.tobytes())) <= 8
    assert result["score"]["depthMm"] == 10000


def test_the_photo_mesh_is_the_baseline_of_a_first_version() -> None:
    train = [keyframe(f"t{i}", i / 10) for i in range(3)]
    data = {"train": train, "held": [keyframe("h", 0.05)], "old": [], "new": [wall()]}
    # The mesh covers the view but for its rim, where a missing surface costs 10 m.
    assert place_judge.judge(data, distance)["before"]["depthMm"] < 1500
    with pytest.raises(ValueError, match="partition"):
        place_judge.judge({**data, "train": []}, distance)
    with pytest.raises(ValueError, match="partition"):
        evaluate([], [], [], [], distance)
