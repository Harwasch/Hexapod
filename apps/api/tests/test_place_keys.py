from collections.abc import Iterator
from datetime import timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.api.place_keys_stub import PlaceGrant, digest, issue, require_place_key
from app.config import get_settings
from app.models.base import utcnow
from app.models.place_key import PlaceKey

ROOT = "/api/v1/scenes"
Proposer = Annotated[PlaceGrant, Depends(require_place_key("model:propose"))]
Anyone = Annotated[PlaceGrant, Depends(require_place_key())]


def probe(db: Session) -> TestClient:
    from app.main import create_app

    app: FastAPI = create_app()

    @app.get("/probe/{scene_id}")
    def scoped(scene_id: UUID, grant: Proposer) -> dict[str, str]:
        return {"scene": str(grant.scene_id), "owner": str(grant.owner_id)}

    @app.get("/probe")
    def anywhere(grant: Anyone) -> list[str]:
        return sorted(grant.scopes)

    def override() -> Iterator[Session]:
        yield db

    app.dependency_overrides[_db] = override
    return TestClient(app)


def test_place_key_states_scopes_and_place(client: TestClient, db: Session) -> None:
    place = UUID(client.post(ROOT, json={"name": "Desk"}).json()["id"])
    other = UUID(client.post(ROOT, json={"name": "Hall"}).json()["id"])
    owner = uuid4()
    key, row = issue(db, owner_id=owner, scene_id=place, scopes=["place:read", "model:propose"])
    reader, _ = issue(db, owner_id=owner, scene_id=place, scopes=["place:read"])
    db.commit()
    assert key.startswith("wo_pk_") and len(key) == 6 + 43
    stored = db.scalar(select(PlaceKey).where(PlaceKey.id == row.id))
    assert stored and stored.key_hash == digest(key) and key not in str(stored.__dict__)
    api = probe(db)

    def get(path: str, token: str) -> int:
        return api.get(path, headers={"Authorization": "Bearer " + token}).status_code

    assert api.get(f"/probe/{place}", headers={"Authorization": "Bearer " + key}).json() == {
        "scene": str(place),
        "owner": str(owner),
    }
    assert row.last_used_at is not None
    assert get(f"/probe/{other}", key) == 403
    assert get(f"/probe/{place}", reader) == 403
    assert api.get("/probe", headers={"Authorization": "Bearer " + reader}).json() == ["place:read"]
    assert api.get("/probe").status_code == 401
    for bad in ("wo_pk_short", key[:-1] + ("A" if key[-1] != "A" else "B"), "x" * 49):
        assert get("/probe", bad) == 401
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    expired = api.get("/probe", headers={"Authorization": "Bearer " + key})
    assert expired.status_code == 401 and expired.json()["code"] == "place_key_expired"
    row.expires_at = None
    row.revoked_at = utcnow()
    db.commit()
    revoked = api.get("/probe", headers={"Authorization": "Bearer " + key})
    assert revoked.status_code == 401 and revoked.json()["code"] == "place_key_revoked"


def test_place_key_writes_only_reach_mcp(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    place = UUID(client.post(ROOT, json={"name": "Desk"}).json()["id"])
    key, _ = issue(db, owner_id=uuid4(), scene_id=place, scopes=["model:propose", "place:read"])
    db.commit()
    auth = {"Authorization": "Bearer " + key}
    # Even with writes open (no write token), a place key is refused off the MCP path.
    open_write = client.post(f"{ROOT}/{place}/agent/tasks", json={"text": "x"}, headers=auth)
    assert open_write.status_code == 401
    assert client.post(f"{ROOT}/{place}/agent/tasks", json={"text": "x"}).is_success
    monkeypatch.setattr(get_settings(), "api_write_token", uuid4().hex)
    for path in ("/tasks", "/enabled"):
        method = client.post if path == "/tasks" else client.put
        refused = method(f"{ROOT}/{place}/agent{path}", json={"text": "x"}, headers=auth)
        assert refused.status_code == 401
    assert client.get(f"{ROOT}/{place}/agent", headers=auth).status_code == 401


def test_issue_refuses_unknown_scopes(client: TestClient, db: Session) -> None:
    place = UUID(client.post(ROOT, json={"name": "Desk"}).json()["id"])
    for scopes in ([], ["admin"], ["place:read", "place:write"]):
        try:
            issue(db, owner_id=uuid4(), scene_id=place, scopes=scopes)
        except ValueError:
            continue
        raise AssertionError(scopes)
