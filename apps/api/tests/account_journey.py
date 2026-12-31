"""Local browser test process. Only the parent has the mail and worker pipe."""

import json
import os
import socket
import threading
from unittest.mock import Mock
from uuid import UUID, uuid4

import uvicorn
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.api.v1 import scenes
from app.config import AuthIssuer, get_settings
from app.db import get_session_factory
from app.main import create_app
from app.models import Job
from app.models.scene import SceneScan
from app.services import worker_wake
from app.storage import get_storage
from tests.test_billing_access import storage
from tests.test_guest_scans import finish


def main() -> None:
    settings = get_settings()
    url = make_url(settings.database_url)
    if url.host != "127.0.0.1" or not (url.database or "").startswith("signin_test_"):
        raise RuntimeError("Use a disposable journey database")
    origin = "http://127.0.0.1:" + str(int(os.environ["E2E_PORT"]))
    settings.api_write_token = uuid4().hex
    settings.organizations = settings.auth_self_hosted = settings.guest_scans = True
    settings.browser_camera = "on"
    settings.livekit_url = "ws://localhost"
    settings.livekit_api_secret = uuid4().hex + uuid4().hex
    settings.livekit_api_key = uuid4().hex
    settings.api_client_ip_header = "X-Journey-Client"
    settings.billing = "test"
    settings.api_warm_start = False
    settings.auth_issuers = [
        AuthIssuer(
            issuer=origin, audience=origin, jwks=origin + "/auth/.well-known/jwks.json", hosted=True
        )
    ]
    app = create_app(settings)
    app.dependency_overrides[get_storage] = storage
    app.dependency_overrides[scenes.room_sensors] = lambda: []
    worker_wake.schedule = Mock()
    channel = socket.socket(fileno=3)

    def send(kind: str, value: str) -> None:
        channel.sendall((json.dumps([kind, value]) + "\n").encode())

    class Inbox:
        def send(self, email: str, secret: str) -> None:
            send(email, secret)

        def ownership(self, email: str, team_id: UUID) -> None:
            send(email, "handover")

    def worker() -> None:
        for line in channel.makefile():
            action, capture = json.loads(line)
            key = UUID(capture)
            with get_session_factory()() as db:
                if action == "finish":
                    finish(db, key)
                job = db.scalar(select(Job).where(Job.capture_id == key))
                scan = db.scalars(select(SceneScan).where(SceneScan.capture_id == key)).one()
                if action == "finish":
                    assert job is None and scan.build_job_id is None
                else:
                    assert job and job.recipe == "browser-mesh" and scan.build_job_id == job.id
                send(action, "ok")

    app.state.invite_sender = Inbox()
    threading.Thread(target=worker, daemon=True).start()
    uvicorn.run(app, uds=os.environ["JOURNEY_SOCKET"], access_log=False, log_level="error")


if __name__ == "__main__":
    main()
