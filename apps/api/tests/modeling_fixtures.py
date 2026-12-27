"""A place with photo keyframes and one published agent version, through the runner's API."""

import base64
from typing import Any

from fastapi.testclient import TestClient

ROOT = "/api/v1/scenes"
POSE = [0, 0, 0, 0, 0, 0, 1]
BOUNDS = [-1] * 3 + [1] * 3


def keyframe(client: TestClient, scene: str, ref: str, preview: bytes | None = None) -> int:
    frame = {
        "id": ref,
        "pose": POSE,
        "bounds": BOUNDS,
        "layer": "photo",
        "class": "keyframe",
        "provenance": "observed",
        "evidenceRefs": [],
    }
    write: dict[str, Any] = dict(op="upsert", element=frame)
    if preview is not None:
        write |= dict(previewBase64=base64.b64encode(preview).decode(), expectedVersion=0)
    response = client.post(scene + "/versions", json=write)
    assert response.is_success, response.text
    return int(response.json()["version"])


def box(key: str, color: int = 17, **extra: Any) -> dict[str, Any]:
    part = dict(pose=POSE, size=[2] * 3, color=color)
    return dict(
        meshFormat="triangles-v1",
        meshBase64=base64.b64encode(bytes(48)).decode(),
        name=key,
        key=key,
        stage="small",
        bounds=BOUNDS,
        parts=[part],
        **extra,
    )


def publish(
    client: TestClient,
    scene: str,
    objects: list[dict[str, Any]],
    *,
    parent: int,
    psnr: float,
    author: str = "opus",
    evidence: tuple[str, ...] = ("kf:1",),
    held: tuple[str, ...] = ("kf:2",),
) -> Any:
    url = scene + "/agent"
    claim = dict(region="room", fingerprint=f"v{parent}", scan=None)
    lease = client.post(url + "/claim", json=claim).json()["lease"]["id"]
    before = dict(psnr=psnr - 1, lpips=0.5, depthMm=20)
    score = dict(before, psnr=psnr)
    draft = dict(
        lease=lease,
        parent=parent,
        author=author,
        reviewer="astra" if author == "opus" else "opus",
        approved=True,
        evidence=list(evidence),
        held=list(held),
        before=before,
        score=score,
        samples=[dict(ref=ref, before=before, repeat=before, score=score) for ref in held],
        objects=objects,
        source="code",
    )
    response = client.post(url + "/versions", json=draft)
    client.post(url + "/steps", json=dict(lease=lease, action="done"))
    return response


def place(client: TestClient, objects: list[dict[str, Any]] | None = None) -> str:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    for ref in ("kf:1", "kf:2"):
        keyframe(client, scene, ref)
    first = publish(client, scene, objects or [box("lamp"), box("chair", 3)], parent=0, psnr=10)
    assert first.is_success, first.text
    return str(scene)
