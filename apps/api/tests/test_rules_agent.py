"""The retired rules-based agent worker's shapes stay stored but out of every scene read."""

from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.config import get_settings

SENSOR = "045246d7-0965-4a2f-a877-0c33764a0907"
POSE = [0, 0, 0, 0, 0, 0, 1]
BOUNDS = [-0.5, -0.5, -0.5, 0.5, 0.5, 0.5]


def element(id: str, layer: str, refs: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "id": id,
        "class": "wall",
        "layer": layer,
        "pose": POSE,
        "bounds": BOUNDS,
        "provenance": "observed",
        "evidenceRefs": refs,
        **extra,
    }


# Rows as the old worker wrote them to the Office place (prod copy, 2026-12-23).
RULES = [
    element("agent:shell:8", "agent/shell", [f"{SENSOR}:1798042467527", f"{SENSOR}:1798042469127"]),
    element(
        "agent:abbd3d9c-66b8-4763-81fa-b0d1826ec91c",
        "agent/big",
        [f"{SENSOR}:1798042467527"],
        provenance="predicted",
        **{"class": "shelf"},
    ),
    element(
        "agent:145428c3-1ced-4e19-942c-7287b0d72f0e",
        "agent/small",
        [
            "library/instances/1/145428c3-1ced-4e19-942c-7287b0d72f0e",
            f"{SENSOR}:1798042470394",
        ],
        provenance="inferred",
        **{"class": "book"},
    ),
]
# The simulated demo's run of the same worker cites kf: keyframes.
RULES.append(element("agent:shell:7", "agent/shell", [f"kf:{SENSOR}:1798049971173"]))
# Non-mesh harness commits can have just keyframes. A model may also
# cite a mesh format, version or judge scores.
HARNESS = element(
    "agent:model:desk",
    "agent/big",
    [
        "agent/triangles-v1",
        f"kf:{SENSOR}:1798042467527",
        "agent/version/3",
        "judge/lpips:0.361",
        "judge/psnr:16.38",
    ],
    provenance="inferred",
    **{"class": "desk"},
)


def test_rules_shapes_hidden_and_harness_commits_shown(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Office"}).json()["id"]
    # A copied harness element gets a fresh agent:<uuid> id but keeps its evidence.
    plain = element("agent:model:wall", "agent/shell", [f"kf:{SENSOR}:1"])
    scored = element(f"agent:{uuid4()}", "agent/big", [f"{SENSOR}:2", "judge/score"])
    copied = {**HARNESS, "id": f"agent:{uuid4()}"}
    model = element("agent:model", "agent", ["agent/version/3"], **{"class": "glb"})
    mesh = element(f"mesh:{SENSOR}:14", "mesh", [SENSOR], **{"class": "chunk"})
    visible = [HARNESS, plain, scored, copied, model, mesh]
    for row in [*RULES, *visible]:
        assert client.post(path + "/versions", json={"op": "upsert", "element": row}).is_success

    def ids(route: str) -> set[str]:
        body = client.get(path + route).json()
        return {e["id"] for e in (body["elements"] if route == "/snapshot" else body)}

    shown = {row["id"] for row in visible}
    assert ids("/snapshot") == ids("/elements") == shown
    # Never deleted: one setting brings them back.
    monkeypatch.setattr(get_settings(), "scene_hide_rules_agent", False)
    assert ids("/snapshot") == shown | {e["id"] for e in RULES}
