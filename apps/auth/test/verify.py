"""Exercise the real FastAPI gate, including the live JWKS lookup."""

import os
import secrets
import sys
from collections.abc import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import AuthIssuer, Settings
from app.main import create_app

origin, org, status, *route = sys.argv[1:]
staff = route == ["staff"]
db = create_engine(
    make_url(os.environ["AUTH_TEST_DATABASE_URL"]).set(
        drivername="postgresql+psycopg", username="app_runtime"
    )
)
settings = Settings(
    _env_file=None,
    auth_self_hosted=True,
    organizations=True,
    api_warm_start=False,
    staff_login=staff,
    api_service_keys="live=" + secrets.token_hex(32),
    billing="off",
    data_export=False,
    legal_live=False,
    tenant_rls=os.environ.get("TENANT_RLS") == "true",
    auth_issuers=[
        AuthIssuer(
            issuer=origin,
            audience=origin,
            jwks=origin + "/auth/.well-known/jwks.json",
            hosted=True,
        )
    ],
)
app = create_app(settings)


def session() -> Iterator[Session]:
    with Session(db, expire_on_commit=False) as made:
        yield made


app.dependency_overrides[_db] = session
with TestClient(app) as c:
    h = {"Authorization": "Bearer " + sys.stdin.read(), "X-Organization": org}
    result = (
        c.post("/api/v1/staff/session", headers=h, json={"reason": "recovery"})
        if staff
        else c.get("/api/v1/people/me", headers=h)
    )
    assert result.status_code == int(status), result.status_code
