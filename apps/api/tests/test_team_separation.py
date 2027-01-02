"""Team route contracts with hosted sign-in and a shared PostgreSQL transaction."""

import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.routing import Mount, WebSocketRoute
from starlette.staticfiles import StaticFiles

from app.models import BundleSegment, CaptureFile, ScanRequest
from app.models.account import Account, Person
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.services.ratelimit import RateLimits
from app.worker.claim import claim_next
from tests.team_data import OTP, SEGMENT, UPLOAD, Team, World, frame, owned_tables, snapshot
from tests.team_data import world as world
from tests.test_bundle_segments import DEPTH, ustar
from tests.test_customer_scanning import BUNDLE
from tests.test_draw import CAL
from tests.test_organizations import Headers, V, login, profile
from tests.test_team_exit import state


def operations(routes: Any, prefix: str = "") -> Iterator[str]:
    for route in routes:
        # Included Starlette routes carry the fully prefixed path on their wrapper.
        route = getattr(route, "starlette_route", None) or route
        if hasattr(route, "effective_candidates"):
            yield from operations(route.effective_candidates(), prefix)
            yield from operations(route.effective_low_priority_routes(), prefix)
        elif isinstance(route, Mount):
            if isinstance(route.app, StaticFiles):
                yield f"STATIC {prefix}{route.path}"
            else:
                assert route.routes, route.path
                yield from operations(route.routes, prefix + route.path)
        elif isinstance(route, WebSocketRoute):
            yield f"WS {prefix}{route.path}"
        else:
            assert route.methods, route
            for method in route.methods:
                if method != "HEAD" or "GET" not in route.methods:
                    yield f"{method} {prefix}{route.path}"


def policy() -> dict[str, str]:
    return {
        op: role
        for line in Path(__file__).with_name("organization_routes.txt").read_text().splitlines()
        for role, op in [line.split(" ", 1)]
    }


# The policy file supplies explicit reasons for operations outside the customer
# surface. The mounts and the following customer operations need separate cases.
MOUNTS = {"GET /api/v1/privacy/pending", "POST /api/v1/privacy/cancel", "STATIC /api/v1/tiles"}
UNFILLED = {
    "Static development files": {"STATIC /tiles"},
    "Founder enrollment requires the operator": {"POST /me/founder"},
    "Guest scans disabled": {"POST /guest-scans/claim"},
    "Browser camera disabled": {
        "GET /places/{scene_id}/browser-camera",
        "POST /places/{scene_id}/browser-camera",
        "POST /places/{scene_id}/browser-camera/link",
        "POST /places/{scene_id}/browser-camera/{sensor_id}/recordings",
    },
    "Draw requires the founder account": {
        "POST /scenes/{scene_id}/draw",
        "GET /scenes/{scene_id}/draw/status",
        "GET /scenes/{scene_id}/draw/jobs",
        "GET /scenes/{scene_id}/draw/jobs/{draw_id}",
        "POST /scenes/{scene_id}/draw/jobs/{draw_id}/cancel",
        "PUT /scenes/{scene_id}/draw/jobs/{draw_id}/score",
        "GET /scenes/{scene_id}/draw/jobs/{draw_id}/picture",
        "GET /scenes/{scene_id}/draw/jobs/{draw_id}/real-photo",
    },
    "Alert creation disabled for teams": {"POST /scenes/{scene_id}/alerts"},
}


def short(op: str) -> str:
    return op.replace(" /api/v1/", " /").replace(" /v1/", " /")


def reasons() -> dict[str, str]:
    return {route: reason for reason, routes in UNFILLED.items() for route in routes}


def group(op: str) -> str:
    _, path = short(op).split()
    root = path.split("/")[1]
    if root == "scenes" and " /v1/" in op:
        return "legacy"
    if root in {"places", "scenes", "captures"}:
        return root
    return "account"


def test_inventory(world: World) -> None:
    app: Any = world.api.app
    served = set(operations(app.routes))
    roles = policy()
    assert served == set(roles) | MOUNTS
    assert len(served) == 501
    assert set(reasons()) <= {short(op) for op in served}
    assert set(roles.values()) == {"viewer", "editor", "admin", "owner", "public", "docs", "deny"}
    missing = {}
    filled = fillers(world.b)
    for op in sorted(served):
        role = roles.get(op)
        if role in ("docs", "deny"):
            missing[op] = (
                "API documentation" if role == "docs" else "No team role in organization_routes.txt"
            )
        elif short(op) in reasons():
            missing[op] = reasons()[short(op)]
        else:
            assert short(op) in filled, op
    print(f"Operations {len(served)}, UNFILLED {len(missing)}")  # noqa: T201
    for op, why in missing.items():
        print(f"UNFILLED {op} | {why}")  # noqa: T201


def test_seed(world: World) -> None:
    assert world.a.identifiers.isdisjoint(world.b.identifiers)
    for data in (world.a, world.b):
        assert not {name for name, _ in data.rows - world.baseline}
        assert not (missing := owned_tables() - {name for name, row in data.rows}), sorted(missing)


def fillers(data: Team) -> dict[str, Any]:
    ids = data.ids
    name = data.name
    scan = ids["scan_id"]
    cid = ids["capture_id"]
    when = utcnow().isoformat()
    body: dict[str, Any] = {
        "POST /me/verify": {"action": "new_team", "otp": OTP},
        "POST /invites": {"email": name + "new@example.com", "role": "viewer"},
        "POST /invites/accept": {"token": ids["invite_token"]},
        "PATCH /memberships/{person_id}": {"role": "editor"},
        "POST /organization/transfer": {"personId": ids["person_id"]},
        "PATCH /organization": {"name": name + "new"},
        "POST /organizations": {"name": name + "new"},
        "PATCH /people/me": {"name": name + "new"},
        "POST /me/age": {"confirmed": True},
        "POST /shares/open": {"token": ids["link_token"]},
        "POST /scan-requests": {"name": name, "email": name + "new@example.com"},
        "POST /scan-requests/video": {"token": ids["video"], "size": 3},
        "POST /scan-requests/video/status": {"token": ids["video"]},
        "POST /scan-requests/video/finish": {"token": ids["video"]},
        "PUT /captures/bundles/{bundle_id}": BUNDLE | {"name": name},
        "POST /captures/bundles/{bundle_id}/diff": {"scanId": scan, "files": []},
        "PUT /captures/bundles/{bundle_id}/segments/{segment_id}": SEGMENT,
        "PUT /captures/{capture_id}/bundle-upload": UPLOAD,
        "POST /captures/{capture_id}/files/{file_id}/parts": {"count": 1},
        "POST /captures/{capture_id}/upload-progress": {"fraction": 0.5},
        "POST /places/pairing": {"name": name},
        "POST /places/pairing/redeem": {"code": ids["code"]},
        "POST /places/phone/history": {"scanIds": [scan], "captureIds": [cid]},
        "POST /places/phone/stored": {"captureIds": [cid]},
        "POST /places/{place_id}/observations": {"keyframes": [frame()]},
        "POST /places/{scene_id}/support": {"reason": name},
        "POST /places/{scene_id}/keys": {"label": name, "scopes": ["place:read"]},
        "POST /places/{scene_id}/shares": {"email": name + "share@example.com", "role": "viewer"},
        "POST /places/{scene_id}/links": {"days": 7},
        "POST /places/{scene_id}/scenes/{group}/pose": dict(
            x=1, y=0, z=1, yawDeg=0, uncertaintyM=1, uncertaintyDeg=1
        ),
        "POST /scenes/{scene_id}/token": {"role": "viewer"},
        "POST /scenes/{scene_id}/build": {"scanId": scan},
        "POST /scenes/{scene_id}/agent/versions/{version}/edits": {
            "edits": [{"id": name, "hidden": True}]
        },
        "PATCH /scenes/{scene_id}/alerts/{alert_id}": {"text": name + "new"},
        "POST /scenes/{scene_id}/agent/runs": {"route": "ours"},
        "PUT /scenes/{scene_id}/agent/enabled": {"enabled": True},
        "POST /scenes/{scene_id}/scans/{scan_id}/upload-progress": {"fraction": 0.5},
        "POST /scenes/{scene_id}/scans/{scan_id}/improve": {"option": "detail"},
        "POST /scenes/{scene_id}/scans/{scan_id}/events": {
            "type": "relocalized",
            "relocalizedAt": when,
            "cameraPose": [int(i % 5 == 0) for i in range(16)],
        },
        "PUT /scenes/{scene_id}/sensors/{sensor_id}/calibration": CAL,
        "POST /tapo/preview": {},
        "POST /scenes/{scene_id}/tapo/device": {"approve": False},
    }
    for root in ("places", "scenes"):
        body[f"PATCH /{root}/{{scene_id}}"] = {"keepImproving": True}
        body[f"POST /{root}/phone"] = {"scanId": scan, "name": name}
        body[f"POST /{root}/phone/{{scan_id}}/match"] = {}
    return dict.fromkeys(EMPTY) | body


EMPTY = {
    "GET /privacy/pending",
    "POST /privacy/cancel",
    "GET /places/phone/{scan_id}/suggestion/thumbnail",
    "GET /scenes/{scene_id}/lod/mesh/{level}",
    "POST /live/wake",
    "POST /scenes/{scene_id}/agent/rollback/{version}",
    "GET /scenes/{scene_id}/agent/versions/{version}",
    "GET /scenes/{scene_id}/agent/versions/{version}/compare",
    "GET /scenes/{scene_id}/agent/versions/{version}/elements/{key}/mesh",
    "POST /scenes/{scene_id}/agent/versions/{version}/restore",
    "DELETE /invites/{invite_id}",
    "DELETE /memberships/{person_id}",
    "DELETE /places/{scene_id}/support/{grant_id}",
    "GET /activity",
    "GET /activity.csv",
    "GET /invites",
    "GET /memberships",
    "GET /places/{scene_id}/support",
    "POST /invites/{invite_id}/resend",
    "DELETE /places/{place_id}",
    "DELETE /places/{place_id}/scans/{scan_id}",
    "DELETE /places/{scene_id}/keys/{key_id}",
    "DELETE /places/{scene_id}/shares/{share_id}",
    "DELETE /scenes/{place_id}/scans/{scan_id}",
    "DELETE /scenes/{scene_id}",
    "DELETE /scenes/{scene_id}/agent/runs/{run_id}",
    "DELETE /scenes/{scene_id}/alerts/{alert_id}",
    "DELETE /scenes/{scene_id}/tapo",
    "GET /places/{scene_id}/keys",
    "GET /places/{scene_id}/shares",
    "GET /scenes/{scene_id}/agent/options",
    "GET /scenes/{scene_id}/agent/runs",
    "GET /scenes/{scene_id}/agent/runs/{run_id}",
    "GET /scenes/{scene_id}/tapo",
    "POST /captures/bundles/{bundle_id}/segments/{segment_id}/complete",
    "POST /captures/{capture_id}/files/{file_id}/abort",
    "POST /captures/{capture_id}/files/{file_id}/complete",
    "POST /captures/{capture_id}/process-bundle",
    "POST /places/phone/{scan_id}/stop",
    "POST /places/{place_id}/pairing",
    "POST /places/{place_id}/restore",
    "POST /places/{place_id}/scans/{scan_id}/restore",
    "POST /places/{scene_id}/placements/{batch}/undo",
    "POST /scenes/phone/{scan_id}/stop",
    "POST /scenes/{place_id}/restore",
    "POST /scenes/{place_id}/scans/{scan_id}/restore",
    "POST /scenes/{scene_id}/agent/runs/{run_id}/terminal",
    "POST /scenes/{scene_id}/tapo",
    "DELETE /me",
    "DELETE /organization",
    "POST /organization/cancel-deletion",
    "GET /captures/{capture_id}",
    "GET /captures/{capture_id}/model.glb",
    "GET /captures/{capture_id}/splat.ply",
    "GET /entitlements",
    "GET /me",
    "GET /organizations",
    "GET /people/me",
    "GET /places/{scene_id}/lod",
    "GET /places/{scene_id}/scenes",
    "GET /scenes",
    "GET /scenes/active",
    "GET /scenes/starts",
    "GET /scenes/{scene_id}",
    "GET /scenes/{scene_id}/activity",
    "GET /scenes/{scene_id}/agent",
    "GET /scenes/{scene_id}/agent/enabled",
    "GET /scenes/{scene_id}/alerts",
    "GET /scenes/{scene_id}/chunks",
    "GET /scenes/{scene_id}/elements",
    "GET /scenes/{scene_id}/events",
    "GET /scenes/{scene_id}/history",
    "GET /scenes/{scene_id}/library",
    "GET /scenes/{scene_id}/library/{kind}/{version}/{key}",
    "GET /scenes/{scene_id}/lod",
    "GET /scenes/{scene_id}/previews/{version}",
    "GET /scenes/{scene_id}/scans/{scan_id}/improve-options",
    "GET /scenes/{scene_id}/scans/{scan_id}/progress",
    "GET /scenes/{scene_id}/sensors",
    "GET /scenes/{scene_id}/sensors/{sensor_id}",
    "GET /scenes/{scene_id}/sensors/{sensor_id}/calibration",
    "GET /scenes/{scene_id}/sensors/{sensor_id}/placement-attempts",
    "GET /scenes/{scene_id}/sim/manifest",
    "GET /scenes/{scene_id}/snapshot",
    "GET /scenes/{scene_id}/thumbnail/{version}",
    "GET /scenes/{scene_id}/versions",
    "GET /sites",
    "GET /sites/{site_id}",
    "POST /organization/leave",
}


def prepare(world: World, data: Team, op: str, body: Any) -> Any:
    ids = data.ids
    if op.endswith(("/tapo/device", "/tapo/preview")):
        response = world.api.post(V + "/tapo/device", json={"computer": data.name})
        assert response.is_success, response.text
        return body | {"requestId": response.json()["requestId"]}
    if op.endswith("/video/finish"):
        started = world.api.post(
            V + "/scan-requests/video", headers=data.members["owner"], json=body | {"size": 3}
        )
        assert started.is_success
        with Session(world.conn) as db:
            video = db.scalars(select(ScanRequest).where(ScanRequest.name == data.name)).one()
            assert video.video_upload_id and video.video_key
            etag = part(world, video.video_key, video.video_upload_id, b"abc")
        return body | {"parts": [etag]}
    if op.endswith(("/complete", "/abort")):
        with Session(world.conn, join_transaction_mode="create_savepoint") as db:
            # Each completion consumes its own multipart upload in the in-memory bucket.
            row: CaptureFile | BundleSegment
            if "/segments/" in op:
                row = db.get_one(BundleSegment, UUID(ids["segment_id"]))
                content = ustar(DEPTH[:1])
            else:
                row = db.get_one(CaptureFile, UUID(ids["file_id"]))
                content = b"abc"
            row.upload_id = world.storage.create_multipart(
                row.storage_key, "application/octet-stream"
            )
            etag = part(world, row.storage_key, row.upload_id, content)
            db.commit()
            if op.endswith("/complete"):
                return {"parts": [{"partNumber": 1, "etag": etag}]}
    if (
        "/agent/" not in op
        and op.endswith(("/restore", "/cancel-deletion", "/build", "/improve", "/process-bundle"))
    ) or (op.startswith("DELETE") and op.endswith("/{scan_id}")):
        with Session(world.conn, join_transaction_mode="create_savepoint") as db:
            if op.endswith(("/improve", "/process-bundle")):
                from app.models import UploadStatus

                db.get_one(CaptureFile, UUID(ids["file_id"])).status = UploadStatus.COMPLETE
                visit = db.get_one(SceneScan, UUID(ids["scan_id"]))
                visit.capture_id = UUID(ids["capture_id"])
                visit.stopped_at = utcnow()
            elif op.endswith(("/build", "/{scan_id}")):
                db.get_one(SceneScan, UUID(ids["scan_id"])).stopped_at = utcnow()
            elif op.endswith("/cancel-deletion"):
                from app.services.account_deletion import authorize_team_deletion

                team = UUID(data.members["owner"]["X-Organization"])
                authorize_team_deletion(db, team)
                db.get_one(Account, team).deleted_at = utcnow()
            elif "/scans/" in op:
                db.get_one(SceneScan, UUID(ids["scan_id"])).deleted_at = utcnow()
            else:
                db.get_one(Scene, UUID(ids["scene_id"])).deleted_at = utcnow()
            db.commit()
    return body


def part(world: World, key: str, upload: str, content: bytes) -> str:
    return str(
        world.storage._client.upload_part(
            Bucket=world.storage.bucket, Key=key, UploadId=upload, PartNumber=1, Body=content
        )["ETag"]
    )


def names_of(data: Team, operation: str) -> dict[str, str]:
    """The ids an operation is called with. A few need their own row."""
    ids = data.ids.copy()
    op = short(operation)
    if op.endswith("/suggestion/thumbnail"):
        ids["scan_id"] = ids["pending"]
    if op.endswith("/edits"):
        ids["version"] = "2"
    if op == "POST /scenes/{scene_id}/tapo":
        ids["scene_id"] = ids["paired"]
    if op == "POST /places/{place_id}/pairing":
        ids["place_id"] = ids["paired"]
    if op.endswith(("/model.glb", "/splat.ply")):
        ids["capture_id"] = ids["job_capture"]
    return ids


def query(op: str, ids: dict[str, str]) -> dict[str, str]:
    params = {}
    if op.endswith("/history") and op.startswith("GET"):
        params["at"] = utcnow().isoformat()
    if op.endswith("/chunks"):
        params["versions"] = ids["chunk"]
    if op in ("GET /activity", "GET /activity.csv"):
        params["target_id"] = ids["key_id"]
    return params


def control(
    world: World, data: Team, operation: str, h: Headers, body: Any, implicit: bool
) -> None:
    api = world.api
    state(api).rate_limits = RateLimits()
    op = short(operation)
    method, path = operation.split()
    ids = names_of(data, operation)
    world.rooms[:] = [(UUID(ids["scene_id"]), UUID(ids["sensor_id"]))]
    params = query(op, ids)
    save = world.conn.begin_nested()
    try:
        # An unnamed list or organization operation acts on a shared home.
        # Object controls also exercise membership outside the caller's home.
        if implicit and (
            group(operation) == "account" or op in {"GET /scenes", "GET /scenes/active"}
        ):
            me = profile(api, h)
            assert me["organization"]["id"] == me["homeOrganizationId"]
            with Session(world.conn, join_transaction_mode="create_savepoint") as db:
                member = db.get_one(Person, UUID(me["id"]))
                db.get_one(Account, UUID(me["homeOrganizationId"])).principal_id = None
                db.flush()
                member.legacy_account_id = UUID(data.members["owner"]["X-Organization"])
                db.get_one(Account, member.legacy_account_id).principal_id = member.principal_id
                db.commit()
        payload = prepare(world, data, op, body)
        r = api.request(
            method,
            path.format(**ids),
            headers=h,
            json=payload,
            params=params,
            follow_redirects=False,
        )
        if path.endswith(("/model.glb", "/splat.ply")):
            assert r.status_code == 307 and "/" + ids["job_capture"] + "/" in r.headers["location"]
        elif op == "POST /scenes/{scene_id}/agent/runs":
            assert r.status_code == 409 and r.json()["code"] == "not_offered"
        elif op.endswith("/terminal"):
            assert r.status_code == 409 and r.json()["code"] == "agent_disabled"
        elif not r.is_success:
            raise AssertionError((operation, r.status_code, r.text[:240]))
        elif path.endswith(("/token", "/phone", "/match")):
            claims = jwt.decode(
                r.json()["token"], state(api).settings.livekit_api_secret, algorithms=["HS256"]
            )
            assert claims["video"]["room"] == "scene-" + ids["scene_id"]
        elif path.endswith("/parts"):
            parts = r.json()["parts"]
            assert parts and all(ids["storage_key"] in p["url"] for p in parts)
        elif op in {"GET /scenes", "GET /scenes/active"}:
            assert ids["scene_id"] in r.text
        elif op == "GET /sites":
            assert ids["site_id"] in r.text
        elif op == "POST /me/verify":
            assert r.json()["proof"]
        elif op == "GET /people/me":
            assert r.json()["organization"]["id"] == data.members["owner"]["X-Organization"]
        elif op == "GET /scenes/{scene_id}":
            assert r.json()["name"] == data.name
        elif op.startswith("PATCH /") and op.endswith("/{scene_id}"):
            with Session(world.conn) as db:
                assert db.get_one(Scene, UUID(ids["scene_id"])).keep_improving
        elif op.endswith("/chunks"):
            assert r.content
        elif op.endswith("/sim/manifest"):
            assert data.name in r.text
        other = world.a if data is world.b else world.b
        other.check(str(r.headers).encode() + r.content)
        after = snapshot(world.conn)
        assert not {name for name, _ in other.rows - after}, operation
        for _, row in after - world.baseline:
            other.check(row.encode())
    finally:
        save.rollback()


ROLES = ("viewer", "editor", "admin", "owner")
HANDOFF = {
    "POST /captures/{capture_id}/files/{file_id}/abort",
    "POST /captures/{capture_id}/upload-progress",
}


def participants(world: World, data: Team, op: str, rank: str) -> Iterator[tuple[str, Headers]]:
    from app.services import handoff
    from tests.test_scan_lockdown import bearer

    if op in HANDOFF:
        key = handoff.key_for(state(world.api).settings)
        yield (
            "handoff",
            bearer(handoff.issue(key, UUID(data.ids["capture_id"]), now=int(utcnow().timestamp()))),
        )
    elif op.startswith(("GET /privacy/", "POST /privacy/")):
        yield "recovery", data.recovery
    elif op in ("POST /invites/accept", "DELETE /me"):
        yield "personal", data.invitee
    elif op == "POST /shares/open":
        yield "anonymous", {}
    else:
        for role in ROLES[ROLES.index(rank) :]:
            # Resuming a bundle or segment uses the installation that registered it.
            if (
                "/segments/" in op or op == "PUT /captures/bundles/{bundle_id}"
            ) and role != "owner":
                continue
            # The sole owner stays with the team. Its other members can leave.
            if op == "POST /organization/leave" and role == "owner":
                continue
            if data is world.b and role != (
                "viewer" if op == "POST /organization/leave" else "owner"
            ):
                continue
            headers = data.members[role]
            yield role, headers
            if data is world.a and not op.endswith("/cancel-deletion"):
                yield (
                    role + " implicit",
                    {k: v for k, v in headers.items() if k != "X-Organization"},
                )
        if op in {
            "GET /scenes/{scene_id}",
            "GET /scenes/{scene_id}/snapshot",
            "POST /scenes/{scene_id}/token",
        }:
            yield "link", data.link
            yield "key", data.key


@pytest.mark.parametrize("section", ["account", "places", "scenes", "legacy", "captures"])
def test_controls(world: World, section: str) -> None:
    app: Any = world.api.app
    roles = policy()
    served = sorted(set(operations(app.routes)))
    counts: Counter[str] = Counter()
    for data in (world.b, world.a):
        bodies = fillers(data)
        for op in served:
            if group(op) != section or roles.get(op) in {"deny", "docs"} or short(op) in reasons():
                continue
            callers = list(participants(world, data, short(op), roles.get(op, "personal")))
            assert callers, op
            for label, headers in callers:
                try:
                    control(
                        world, data, op, headers, bodies[short(op)], label.endswith(" implicit")
                    )
                except Exception as exc:
                    raise AssertionError(f"{section} {data.name} {label} {op}") from exc
                counts[data.name + " " + label] += 1
    print(section, dict(counts))  # noqa: T201


# A secret that opens something by itself. Whoever holds it may use it.
SECRETS = {
    "POST /shares/open",
    "POST /places/pairing/redeem",
    "POST /scan-requests/video",
    "POST /scan-requests/video/status",
    "POST /scan-requests/video/finish",
    "POST /tapo/preview",
    "POST /scenes/{scene_id}/tapo/device",
}
# The caller picks the id of a new row, so a free id is accepted and a taken one refused.
CHOSEN = {
    "POST /places/phone",
    "POST /scenes/phone",
    "POST /captures/bundles/{bundle_id}/diff",
    "PUT /captures/bundles/{bundle_id}",
    "PUT /captures/bundles/{bundle_id}/segments/{segment_id}",
}


def outsiders(world: World, section: str) -> Iterator[tuple[str, Headers]]:
    """Everyone who has no business with the second team."""
    from app.services import handoff
    from tests.test_scan_lockdown import bearer

    a, b = world.a, world.b
    for role in ROLES:
        yield role, a.members[role]
    for role in ("viewer", "owner"):
        yield (
            role + " implicit",
            {k: v for k, v in a.members[role].items() if k != "X-Organization"},
        )
    theirs = {"X-Organization": b.members["owner"]["X-Organization"]}
    yield "owner naming the other team", a.members["owner"] | theirs
    yield "personal", a.invitee
    yield "personal naming the other team", a.invitee | theirs
    yield "former member", b.former
    yield "former member naming the team", b.former | theirs
    yield "link", a.link
    yield "key", a.key
    yield "anonymous", {}
    if section == "captures":
        key = handoff.key_for(state(world.api).settings)
        now = int(utcnow().timestamp())
        yield "handoff", bearer(handoff.issue(key, UUID(a.ids["capture_id"]), now=now))


def swap(value: Any, old: str, new: str) -> Any:
    return json.loads(json.dumps(value).replace(old, new))


def ask(world: World, op: str, h: Headers, path: str, body: Any, params: Any) -> tuple[int, bytes]:
    state(world.api).rate_limits = RateLimits()
    r = world.api.request(
        op.split()[0], path, headers=h, json=body, params=params, follow_redirects=False
    )
    return r.status_code, str(r.headers).encode() + b"\r\n\r\n" + r.content


UUIDS = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def shape(status: int, content: bytes) -> tuple[int, str]:
    # Ids and times aside, two refusals read alike.
    body = content.split(b"\r\n\r\n", 1)[1].decode(errors="replace")
    return status, re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(?:Z|\+00:00)?", "", UUIDS.sub("*", body))


def aims(world: World, op: str) -> Iterator[tuple[str, str, Any, Any]]:
    """The request with all ids of the other team, then one of its ids among our own,
    then one of ours among theirs."""
    a, b = names_of(world.a, op), names_of(world.b, op)
    path = op.split()[1]
    # Names in a body are the caller's own words.
    ours = fillers(replace(world.a, name="plain", ids=a))[short(op)]
    theirs = fillers(replace(world.b, name="plain", ids=b))[short(op)]
    yield "all", path.format(**b), theirs, query(short(op), b)
    sent = path.format(**a) + json.dumps([ours, query(short(op), a)])
    used = sorted({a[k]: k for k in a if UUIDS.fullmatch(a[k]) and a[k] in sent}.values())
    if len(used) > 1:
        for k in used:
            yield (
                "their " + k,
                path.format(**a).replace(a[k], b[k]),
                swap(ours, a[k], b[k]),
                swap(query(short(op), a), a[k], b[k]),
            )
            yield (
                "our " + k,
                path.format(**b).replace(b[k], a[k]),
                swap(theirs, b[k], a[k]),
                swap(query(short(op), b), b[k], a[k]),
            )


def own(world: World, h: Headers) -> set[bytes]:
    """A former member's profile and home are theirs, and were made with the team's data."""
    if h.get("Authorization") != world.b.former["Authorization"]:
        return set()
    save = world.conn.begin_nested()
    try:
        me = profile(world.api, world.b.former)
    finally:
        save.rollback()
    return {me["id"].encode(), me["homeOrganizationId"].encode()}


def probe(
    world: World,
    op: str,
    h: Headers,
    aim: tuple[str, str, Any, Any],
    mine: set[bytes],
    words_ok: bytes = b"",
) -> list[str]:
    """What is wrong with the answer. Nothing, when the teams are apart."""
    _, path, body, params = aim
    b = world.b
    foreign = b.identifiers - mine
    wrong = []
    save = world.conn.begin_nested()
    try:
        prepared = prepare(world, b, short(op), body)
        world.rooms[:] = [(UUID(t.ids["scene_id"]), UUID(t.ids["sensor_id"])) for t in (world.a, b)]
        before = snapshot(world.conn)
        status, content = ask(world, op, h, path, prepared, params)
        after = snapshot(world.conn)
        sent = path + json.dumps([prepared, params])
        known = {i.encode() for i in UUIDS.findall(sent)}
        words = content.replace(path.encode(), b"")
        if mine:
            words = words.replace(b.name.encode() + b"past@example.com", b"")
        if words_ok:
            words = words.replace(words_ok, b"")
        # A refusal may repeat a name out of the address.
        if b.name.encode() in words and (status < 400 or b.name not in sent):
            wrong.append("reads a name")
        if b.ids["storage_key"].encode() in content:
            wrong.append("reads a storage address")
        if found := (foreign & set(re.findall(UUIDS.pattern.encode(), content))) - known:
            wrong.append(f"reads {len(found)} ids")
        lost = {(t, row) for t, row in before - after if any(i in row.encode() for i in foreign)}
        if lost:
            wrong.append(f"changes {sorted({t for t, _ in lost})}")
        made = {t for t, row in after - before if any(i in row.encode() for i in foreign)}
        if made - {t for t, _ in lost}:
            wrong.append(f"writes {sorted(made)}")
    finally:
        save.rollback()
    # An id that nobody has gets the same answer.
    strange = {i: str(uuid4()) for i in UUIDS.findall(sent) if i.encode() in foreign}
    if short(op) in CHOSEN:
        if status < 400:
            wrong.append(f"accepted {status}")
    elif strange:
        for old, new in strange.items():
            path, prepared, params = (
                path.replace(old, new),
                swap(prepared, old, new),
                swap(params, old, new),
            )
        save = world.conn.begin_nested()
        try:
            unknown = ask(world, op, h, path, prepared, params)
        finally:
            save.rollback()
        if shape(status, content) != shape(*unknown):
            wrong.append(f"answers {status}, and {unknown[0]} to an unknown id")
    return wrong


SECTIONS = ["account", "places", "scenes", "legacy", "captures"]


@pytest.mark.parametrize("section", SECTIONS)
def test_apart(world: World, section: str) -> None:
    app: Any = world.api.app
    roles = policy()
    counts: Counter[str] = Counter()
    problems = []
    for op in sorted(set(operations(app.routes))):
        if (
            group(op) != section
            or roles.get(op) in {"deny", "docs"}
            or short(op) in reasons()
            or short(op) in SECRETS
        ):
            continue
        for label, h in outsiders(world, section):
            mine = own(world, h)
            for aim in aims(world, op):
                counts[label] += 1
                problems += [
                    f"{op} | {label} | {aim[0]} | {w}" for w in probe(world, op, h, aim, mine)
                ]
    print(section, dict(counts))  # noqa: T201
    assert not problems, "\n".join([f"{len(problems)} problems", *problems])


def test_one_shared_place(world: World) -> None:
    """Access to one place of a team opens none of its others."""
    from tests.test_scan_lockdown import bearer

    app: Any = world.api.app
    roles = policy()
    b = world.b
    owner, place = b.members["owner"], b.ids["paired"]
    save = world.conn.begin_nested()
    counts: Counter[str] = Counter()
    problems = []
    try:
        state(world.api).rate_limits = RateLimits()

        def post(path: str, h: Headers = owner, **body: Any) -> Any:
            r = world.api.post(V + path, headers=h, json=body)
            assert r.is_success, r.text
            return r.json()

        opened = post("/shares/open", {}, token=post(f"/places/{place}/links")["token"])
        scopes = ["place:view", "place:read"]
        key = post(f"/places/{place}/keys", label="plain", scopes=scopes)["key"]
        guest = login(world.api, "guest")
        post(f"/places/{place}/shares", email="guest@example.com", role="editor")
        callers = {"link": bearer(opened["bearer"]), "key": bearer(key), "editor by email": guest}
        for h in callers.values():
            assert world.api.get(V + f"/scenes/{place}", headers=h).is_success
        # What the shared place itself shows.
        mine = {place.encode(), b.ids["pending"].encode(), owner["X-Organization"].encode()}
        for op in sorted(set(operations(app.routes))):
            if "{scene_id}" not in op and "{place_id}" not in op and "{scan_id}" not in op:
                continue
            if roles.get(op) in {"deny", "docs"} or short(op) in reasons() or short(op) in SECRETS:
                continue
            ids = names_of(b, op)
            if place in (ids["scene_id"], ids["place_id"]):
                continue  # these run on the shared place itself
            path = op.split()[1]
            body = fillers(replace(b, name="plain", ids=ids))[short(op)]
            params = query(short(op), ids)
            aims = [("another place", path.format(**ids), body, params)]
            inside = ids | {"scene_id": place, "place_id": place}
            sent = path.format(**inside) + json.dumps([body, params])
            if place in sent and set(UUIDS.findall(sent)) - {place, b.ids["pending"]}:
                aims.append(("a part of another place", path.format(**inside), body, params))
            for label, h in callers.items():
                for aim in aims:
                    counts[label] += 1
                    found = probe(world, op, h, aim, mine, b.name.encode() + b"paired")
                    problems += [f"{op} | {label} | {aim[0]} | {w}" for w in found]
    finally:
        save.rollback()
    print("one place", dict(counts))  # noqa: T201
    assert not problems, "\n".join([f"{len(problems)} problems", *problems])


def test_closed_to_customers(world: World) -> None:
    """Operations without a team role refuse every customer, for any id."""
    app: Any = world.api.app
    roles = policy()
    ids = world.b.ids
    problems = []
    closed = [op for op in sorted(set(operations(app.routes))) if roles.get(op) == "deny"]
    for op in closed:
        method, path = op.split()
        if method == "WS" or path.endswith("/mcp"):
            continue  # a place key's own endpoint: test_mcp.py keeps it to its place
        path = re.sub(r"{(\w+)(:\w+)?}", lambda m: ids.get(m[1], ids["scene_id"]), path)
        for label, h in (
            ("their owner", world.b.members["owner"]),
            ("our owner", world.a.members["owner"]),
            ("link", world.b.link),
            ("key", world.b.key),
        ):
            save = world.conn.begin_nested()
            try:
                before = snapshot(world.conn)
                status, _ = ask(world, op, h, path, {} if method != "GET" else None, {})
                if status not in (401, 403, 404, 410) or snapshot(world.conn) != before:
                    problems.append(f"{op} | {label} | {status}")
            finally:
                save.rollback()
    print(f"Closed to customers {len(closed)}")  # noqa: T201
    assert not problems, "\n".join([f"{len(problems)} problems", *problems])


def test_queue(world: World) -> None:
    save = world.conn.begin_nested()
    try:
        leases(world)
    finally:
        save.rollback()


def leases(world: World) -> None:
    with Session(world.conn, join_transaction_mode="create_savepoint") as db:
        for team in (world.a, world.b):
            job = claim_next(db, worker_id=team.name, lease_s=60, recipes=[team.name])
            assert job and str(job.id) == team.ids["job_id"]
            assert str(job.capture.id) == team.ids["job_capture"]
            assert str(job.capture.owner_id) == team.members["owner"]["X-Organization"]
            assert job.claimed_by == team.name and job.lease_expires_at
            assert [f.storage_key for f in job.capture.files] == [
                f"captures/{job.capture.id}/source/{team.name}"
            ]


def test_personal_lists(world: World) -> None:
    for h, home in (
        (world.b.former, world.b.ids["former_home"]),
        (world.a.invitee, world.a.ids["personal_home"]),
    ):
        for path in ("/organizations", "/scenes", "/sites"):
            save = world.conn.begin_nested()
            try:
                r = world.api.get(V + path, headers=h)
                assert r.status_code == 200
                if path == "/organizations":
                    assert [(item["kind"], item["id"]) for item in r.json()] == [("personal", home)]
                else:
                    assert r.json() == []
                for team in (world.a, world.b):
                    team.check(r.content.replace(home.encode(), b"") + str(r.headers).encode())
            finally:
                save.rollback()


def test_phone_instance(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets
    from uuid import uuid4

    from app.services import phone_key
    from tests.test_customer_scanning import phone
    from tests.test_scan_lockdown import bearer

    value = secrets.token_hex()
    monkeypatch.setattr(
        state(world.api).settings,
        "api_phone_key_hash",
        phone_key.hash_key(value, salt=secrets.token_bytes(16)),
    )
    h = phone(bearer(value))
    scan = str(uuid4())
    save = world.conn.begin_nested()
    try:
        grant = world.api.post(
            V + "/scenes/phone", headers=h, json={"name": "Mobile", "scanId": scan}
        )
        assert grant.is_success
        history = world.api.post(V + "/places/phone/history", headers=h, json={"scanIds": [scan]})
        assert history.is_success and scan in history.text
        after = snapshot(world.conn)
        for data in (world.a, world.b):
            data.check(grant.content + history.content)
            assert not {name for name, _ in data.rows - after}
    finally:
        save.rollback()


def test_included_routes() -> None:
    from fastapi import APIRouter, FastAPI
    from starlette.responses import StreamingResponse

    app = FastAPI(openapi_url=None)
    router = APIRouter()

    @router.websocket("/socket")
    async def socket() -> None:
        pass

    @router.get("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(iter([b"data"]))

    router.mount("/child", FastAPI(openapi_url="/schema", docs_url=None, redoc_url=None))
    app.include_router(router, prefix="/service")
    assert set(operations(app.routes)) == {
        "WS /service/socket",
        "GET /service/stream",
        "GET /service/child/schema",
    }
