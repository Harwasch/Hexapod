"""The retired rules-based agent worker's shapes stay stored but out of every scene read."""

from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.scene import Element
from tests.modeling_fixtures import agent_on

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


def test_rules_shapes_hidden_and_harness_commits_shown(client: TestClient, db: Session) -> None:
    root = "/api/v1/scenes"
    scene = client.post(root, json={"name": "Office"}).json()["id"]
    path = root + "/" + scene
    train, held = f"kf:{SENSOR}:1", f"kf:{SENSOR}:2"
    legacy = [
        *RULES,
        element("agent:shell:1", "agent/shell", [train]),
        element(f"agent:{uuid4()}", "agent/big", [train]),
        element(f"agent:{uuid4()}", "agent/big", ["judge/score", train]),
        element("agent:model", "agent", ["agent/version/3"]),
    ]
    # Recreate pre-reservation rows in storage without relaxing the upsert guard.
    for item in legacy:
        response = client.post(
            path + "/versions", json=dict(op="upsert", element=dict(item, layer="tiles"))
        )
        assert response.is_success
        row = db.get(Element, (UUID(scene), item["id"], response.json()["version"]))
        assert row is not None
        row.data = dict(row.data, layer=item["layer"])
        db.commit()

    for key in (train, held):
        frame = element(key, "photo", [], **{"class": "keyframe"})
        assert client.post(path + "/versions", json=dict(op="upsert", element=frame)).is_success
    agent_on(client, path)
    claim = dict(region="room", fingerprint="scan", scan=None)
    lease = client.post(path + "/agent/claim", json=claim).json()["lease"]["id"]
    before = dict(psnr=12, lpips=0.5, depthMm=300)
    score = dict(before, psnr=15)
    part = dict(pose=POSE, size=[1, 1, 1], color=0)
    obj = dict(name="desk", key="desk", stage="big", bounds=BOUNDS, parts=[part])
    draft = dict(
        lease=lease,
        parent=0,
        author="opus",
        reviewer="astra",
        approved=True,
        evidence=[train],
        held=[held],
        before=before,
        score=score,
        samples=[dict(ref=held, before=before, repeat=before, score=score)],
        objects=[obj],
        source="test",
    )
    assert client.post(path + "/agent/versions", json=draft).is_success
    for rows in (
        client.get(path + "/snapshot").json()["elements"],
        client.get(path + "/elements").json(),
    ):
        visible = {e["id"]: e for e in rows}
        assert set(visible) == {train, held, "agent:model:desk"}
        assert visible["agent:model:desk"]["evidenceRefs"] == [train]
    assert len(client.get(path + "/versions").json()) == len(legacy) + 3
