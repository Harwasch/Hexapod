"""What the agent's objects carry for the live-camera and robot threads: hints, the full
mesh in place metres, a gravity-aligned box and footprint, and the overlap warning."""

import base64
import json
import math
import struct
import zlib
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.api.place_keys_stub import issue
from app.config import get_settings
from app.schemas.modeling import ObjectModel
from tests.modeling_fixtures import box, place, publish

TURN = [0, math.sin(math.pi / 4), 0, math.cos(math.pi / 4)]  # 90 degrees about +Y
EIGHTH = [0, math.sin(math.pi / 8), 0, math.cos(math.pi / 8)]  # 45 degrees about +Y


def triangle(*vertices: tuple[float, float, float], rgb: tuple[int, int, int]) -> bytes:
    return b"".join(struct.pack("<3f3Bx", *v, *rgb) for v in vertices)


def solid(key: str, center: list[float], size: list[float], **extra: Any) -> dict[str, Any]:
    """A parts-only object: one box part, no mesh bytes."""
    half = [s / 2 for s in size]
    return dict(
        meshFormat="triangles-v1",
        key=key,
        name=key,
        stage=extra.pop("stage", "movers"),
        parts=[dict(pose=[*center, 0, 0, 0, 1], size=size, color=0x806040)],
        bounds=[c - h for c, h in zip(center, half, strict=True)]
        + [c + h for c, h in zip(center, half, strict=True)],
        **extra,
    )


def elements(client: TestClient, scene: str) -> dict[str, Any]:
    return {e["id"]: e for e in client.get(scene + "/snapshot").json()["elements"]}


def close(a: list[float], b: list[float], tol: float = 1e-5) -> bool:
    return len(a) == len(b) and all(
        math.isclose(x, y, abs_tol=tol) for x, y in zip(a, b, strict=True)
    )


def test_hints_reach_the_element_and_stay_on_model_objects(client: TestClient) -> None:
    door = dict(
        box("door"), **{"class": "door", "movable": False, "material": "wood", "hinge": "left"}
    )
    chair = dict(box("chair", 3), **{"class": "chair", "movable": True, "material": "fabric"})
    scene = place(client, [door, chair, box("lamp", 5)])
    rows = elements(client, scene)
    assert rows["agent:model:door"]["class"] == "door"
    assert rows["agent:model:door"]["hinge"] == "left"
    assert rows["agent:model:door"]["material"] == "wood"
    assert rows["agent:model:chair"]["movable"] is True
    lamp = rows["agent:model:lamp"]
    # No hints: the class stays the object's name, the rest unknown.
    assert lamp["class"] == "lamp" and lamp["movable"] is None and lamp["material"] is None
    model = client.get(scene + "/agent/versions/1").json()["objects"]
    assert {o["key"]: o["class"] for o in model} == {"door": "door", "chair": "chair", "lamp": None}
    for bad in ({"material": "cardboard"}, {"hinge": "middle"}, {"movable": "yes"}):
        with pytest.raises(ValidationError):
            ObjectModel.model_validate(dict(door, **bad))
    element = {
        "id": "rock",
        "class": "rock",
        "layer": "tiles",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "observed",
        "evidenceRefs": [],
    }
    for extra in ({"movable": True}, {"material": "stone"}, {"hinge": "top"}):
        write = dict(op="upsert", element=dict(element, **extra))
        assert client.post(scene + "/versions", json=write).status_code == 422
    assert client.post(scene + "/versions", json=dict(op="upsert", element=element)).is_success
    rock = elements(client, scene)["rock"]
    assert rock["movable"] is None and rock["box"] is None and rock["footprint"] is None


def test_owner_hint_edits_stick_across_proposals(client: TestClient) -> None:
    scene = place(client, [dict(box("crate"), **{"class": "box", "movable": True})])
    url = scene + "/agent/versions"
    edit = client.post(
        url + "/1/edits", json={"edits": [{"id": "crate", "movable": False, "class": "bin"}]}
    )
    assert edit.is_success, edit.text
    stored = client.get(url + "/2").json()["objects"][0]
    assert stored["movable"] is False and stored["class"] == "bin"
    assert sorted(stored["pinned"]) == ["class", "movable"] and stored["edited"] == 2
    assert elements(client, scene)["agent:model:crate"]["class"] == "bin"
    # The agent proposes its own hints again and changes the material: the owner's stay.
    again = dict(box("crate", 9), **{"class": "box", "movable": True, "material": "plastic"})
    second = publish(client, scene, [again], parent=2, psnr=11)
    assert second.is_success, second.text
    latest = client.get(url + "/3").json()["objects"][0]
    assert latest["movable"] is False and latest["class"] == "bin"
    assert latest["material"] == "plastic"
    same = client.post(url + "/3/edits", json={"edits": [{"id": "crate", "movable": False}]})
    assert same.status_code == 409  # no change


def test_mesh_is_in_place_metres_with_the_offset(client: TestClient) -> None:
    mesh = triangle((0, 0, 0), (1, 0, 0), (0, 0, 1), rgb=(10, 20, 30))
    obj = dict(box("table"), meshBase64=base64.b64encode(mesh).decode())
    scene = place(client, [obj])
    url = scene + "/agent/versions"
    moved = client.post(
        url + "/1/edits", json={"edits": [{"id": "table", "pose": [1, 0, 0, *TURN]}]}
    )
    assert moved.is_success, moved.text
    built = client.get(url + "/1/elements/table/mesh")
    assert built.is_success and built.headers["x-mesh-format"] == "triangles-v1"
    assert built.content == mesh
    shown = client.get(url + "/2/elements/table/mesh")
    rows = [struct.unpack_from("<3f3B", shown.content, 16 * i) for i in range(3)]
    # 90 degrees about +Y takes +x to -z and +z to +x; then one metre along x.
    assert close(list(rows[0][:3]), [1, 0, 0])
    assert close(list(rows[1][:3]), [1, 0, -1])
    assert close(list(rows[2][:3]), [2, 0, 0])
    assert all(row[3:] == (10, 20, 30) for row in rows)
    glb = client.get(url + "/2/elements/table/mesh", params={"format": "glb"})
    assert glb.headers["content-type"] == "model/gltf-binary"
    document = gltf(glb.content)
    assert document["accessors"][0]["count"] == 3 and document["accessors"][2]["count"] == 3
    assert close(document["accessors"][0]["min"], [1, 0, -1])
    assert client.get(url + "/2/elements/sofa/mesh").status_code == 404
    assert client.get(url + "/9/elements/table/mesh").status_code == 404


def gltf(blob: bytes) -> Any:
    magic, version, total = struct.unpack_from("<4sII", blob)
    assert (magic, version, total) == (b"glTF", 2, len(blob))
    length, kind = struct.unpack_from("<I4s", blob, 12)
    assert kind == b"JSON"
    document = json.loads(blob[20 : 20 + length])
    body_length, body_kind = struct.unpack_from("<I4s", blob, 20 + length)
    assert body_kind == b"BIN\x00" and body_length == document["buffers"][0]["byteLength"]
    return document


def photo(w: int = 160, h: int = 120, depth_mm: int = 1000) -> bytes:
    """A full ATX1 grid facing -Z from the origin: (w-1)(h-1)*2 triangles."""
    header = struct.pack("<4s4H11d", b"ATX1", w, h, 16, 12, 0, 0, 0, 0, 0, 0, 1, 16, 16, 8, 6)
    depth = struct.pack(f"<{w * h}H", *([depth_mm] * (w * h)))
    mask = bytes([3]) * ((w - 1) * (h - 1))
    return header + depth + mask + zlib.compress(bytes(16 * 12 * 3))


def test_a_large_photo_object_answers_glb(client: TestClient) -> None:
    raw = photo()
    obj = dict(box("wall"), meshFormat="photo-v1", meshBase64=base64.b64encode(raw).decode())
    scene = place(client, [obj])
    answer = client.get(scene + "/agent/versions/1/elements/wall/mesh")
    assert answer.is_success and answer.headers["content-type"] == "model/gltf-binary"
    document = gltf(answer.content)
    assert document["accessors"][2]["count"] == 3 * 2 * 159 * 119
    lo, hi = document["accessors"][0]["min"], document["accessors"][0]["max"]
    # u = (i + 0.5) / 160 over a 16 px wide image, cx = 8, fx = 16, one metre deep.
    edge = (0.5 / 160 * 16 - 8) / 16
    assert close([lo[0], lo[2], hi[2]], [edge, -1, -1]) and math.isclose(hi[0], -edge, abs_tol=1e-5)
    small = client.get(
        scene + "/agent/versions/1/elements/wall/mesh", params={"format": "triangles-v1"}
    )
    assert len(small.content) == 48 * 2 * 159 * 119


def test_box_and_footprint_are_gravity_aligned(client: TestClient) -> None:
    turned = solid("bench", [2, 0.25, 3], [1.0, 0.5, 0.25])
    turned["parts"][0]["pose"] = [2, 0.25, 3, *EIGHTH]
    scene = place(client, [turned])
    row = elements(client, scene)["agent:model:bench"]
    # The floor hull is taken at 0.1 mm.
    assert close(row["box"]["center"], [2, 0.25, 3], 1e-3)
    assert close(row["box"]["size"], [1.0, 0.5, 0.25], 1e-3)
    q = row["box"]["rotation"]
    assert q[0] == 0 and q[2] == 0  # about +Y only
    # Turned 45 degrees either way: the long side lies along (1, -1) or (1, 1) in (x, z).
    angle = 2 * math.atan2(q[1], q[3])
    assert math.isclose(abs(math.cos(angle)), math.sqrt(0.5), abs_tol=1e-3)
    corners = row["footprint"]
    assert len(corners) == 4
    area = 0.5 * sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(corners, corners[1:] + corners[:1], strict=True)
    )
    assert math.isclose(area, 0.25, abs_tol=1e-3)  # counter-clockwise in (x, z)
    moved = client.post(
        scene + "/agent/versions/1/edits",
        json={"edits": [{"id": "bench", "pose": [1, 0, 0, 0, 0, 0, 1]}]},
    )
    assert moved.is_success
    assert close(elements(client, scene)["agent:model:bench"]["box"]["center"], [3, 0.25, 3], 1e-3)


@pytest.mark.parametrize(
    ("gap", "warned"),
    [(-0.05, True), (-0.005, False), (0.1, False)],
)
def test_overlapping_movables_warn_but_commit(client: TestClient, gap: float, warned: bool) -> None:
    left = solid("left", [0, 0.5, 0], [1, 1, 1], movable=True)
    right = solid("right", [1 + gap, 0.5, 0], [1, 1, 1], movable=True)
    scene = place(client, [box("lamp")])
    answer = publish(client, scene, [left, right], parent=1, psnr=11)
    assert answer.is_success, answer.text
    warnings = answer.json()["warnings"]
    assert bool(warnings) is warned
    steps = client.get(scene + "/agent").json()["steps"]
    noted = [s for s in steps if s["action"] == "warning"]
    assert len(noted) == len(warnings)
    if warned:
        assert warnings == ["Movable left and right overlap by 5 cm"]
        assert noted[0]["note"] == "v2: " + warnings[0]


def test_movables_sinking_into_the_shell_warn(client: TestClient) -> None:
    floor = solid("floor", [0, -0.05, 0], [4, 0.1, 4], stage="shell")
    resting = solid("chair", [0, 0.5, 0], [0.5, 1, 0.5], movable=True)
    sunk = solid("rock", [1, 0.48, 1], [0.5, 1, 0.5], movable=True)
    fixed = solid("pillar", [-1, 0.4, -1], [0.5, 1, 0.5], movable=False)
    hidden_sofa = solid("sofa", [0.2, 0.5, 0], [0.5, 1, 0.5], movable=True)
    scene = place(client, [floor, resting, sunk, fixed, hidden_sofa])
    versions = client.get(scene + "/agent").json()["versions"]
    assert versions[-1]["version"] == 1
    steps = [
        s["note"] for s in client.get(scene + "/agent").json()["steps"] if s["action"] == "warning"
    ]
    assert "v1: Movable rock sinks 2 cm into shell floor" in steps
    assert "v1: Movable chair and sofa overlap by 30 cm" in steps
    assert not any("pillar" in note for note in steps)
    hide = client.post(
        scene + "/agent/versions/1/edits", json={"edits": [{"id": "sofa", "hidden": True}]}
    )
    assert hide.is_success
    assert hide.json()["warnings"] == ["Movable rock sinks 2 cm into shell floor"]


def test_mesh_reads_take_the_owner_or_a_place_key(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    scene = place(client)
    other = place(client)
    url = scene + "/agent/versions/1/elements/lamp/mesh"
    sid = UUID(scene.rsplit("/", 1)[1])
    oid = UUID(other.rsplit("/", 1)[1])
    reader, _ = issue(db, owner_id=uuid4(), scene_id=sid, scopes=["place:read"])
    proposer, _ = issue(db, owner_id=uuid4(), scene_id=sid, scopes=["model:propose"])
    elsewhere, _ = issue(db, owner_id=uuid4(), scene_id=oid, scopes=["place:read"])
    db.commit()
    owner, agent = uuid4().hex, uuid4().hex
    monkeypatch.setattr(get_settings(), "api_write_token", owner)
    monkeypatch.setattr(get_settings(), "agent_write_token", agent)

    def get(token: str | None) -> int:
        headers = {"Authorization": "Bearer " + token} if token else {}
        return client.get(url, headers=headers).status_code

    assert get(None) == 401
    assert get(owner) == 200
    assert get(reader) == 200
    assert get(proposer) == 403
    assert get(elsewhere) == 403
    assert get(agent) == 403
    assert get("wo_pk_" + "x" * 43) == 401
    off = client.put(
        scene + "/agent/enabled",
        json={"enabled": False},
        headers={"Authorization": "Bearer " + owner},
    )
    assert off.is_success
    assert get(reader) == 409
    assert get(owner) == 200
