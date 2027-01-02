"""Local browser test process. Only the parent has the mail and worker pipe."""

import json
import os
import socket
import threading
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import boto3
import uvicorn
from moto import mock_aws
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api.v1 import scenes
from app.config import AuthIssuer, get_settings
from app.db import get_session_factory
from app.main import create_app
from app.models import CaptureFile, Job
from app.models.account import Account, Person
from app.models.privacy import AccountErasure, DataExport
from app.models.scene import SceneScan
from app.services import account_deletion, data_export, full_delete, worker_wake
from app.storage import S3Storage, get_storage


def personal_rows(db: Session, email: str, name: str) -> set[str]:
    # Inspect the complete record, including nested JSON, arrays and quoted auth columns.
    tables = db.scalars(
        text("""SELECT format('%I.%I', n.nspname, c.relname)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.relkind IN ('r','p','m') AND n.nspname NOT LIKE 'pg_%'
        AND n.nspname <> 'information_schema'""")
    )
    return {
        table
        for table in tables
        if db.scalar(
            text(
                f"SELECT EXISTS(SELECT FROM {table} r WHERE strpos(lower(to_jsonb(r)::text), :email)>0 "
                "OR strpos(lower(to_jsonb(r)::text), :name)>0)"
            ),
            dict(email=email.lower(), name=name.lower()),
        )
    }


@mock_aws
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
    settings.data_export = settings.legal_live = True
    settings.terms_version = settings.privacy_version = settings.recording_version = "one"
    settings.provider_version = settings.openai_version = "one"
    settings.api_warm_start = False
    settings.auth_issuers = [
        AuthIssuer(
            issuer=origin, audience=origin, jwks=origin + "/auth/.well-known/jwks.json", hosted=True
        )
    ]
    app = create_app(settings)
    bucket = "journey-objects"
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=bucket)

    class LocalStorage(S3Storage):
        def presign_part(
            self,
            key: str,
            upload_id: str,
            part_number: int,
            *,
            content_length: int | None = None,
            expires_in: int = 3600,
        ) -> str:
            assert part_number == 1 and key.startswith("captures/")
            return origin + "/storage/" + str(UUID(key.split("/")[1]))

    store = LocalStorage(
        bucket=bucket,
        endpoint_url=None,
        access_key="key",
        secret_key="secret",
        region="us-east-1",
        public_base_url="https://cdn.example.com/journey",
    )
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[scenes.room_sensors] = lambda: []
    worker_wake.schedule = Mock()
    channel = socket.socket(fileno=3)

    def send(kind: str, value: str) -> None:
        channel.sendall((json.dumps([kind, value]) + "\n").encode())

    class Inbox:
        def send(self, email: str, secret: str) -> None:
            send(email, secret)

        def share(self, email: str, scene_id: UUID) -> None:
            send(email, str(scene_id))

        def ownership(self, email: str, team_id: UUID) -> None:
            send(email, "handover")

    def worker() -> None:
        for line in channel.makefile():
            action, capture = json.loads(line)
            with get_session_factory()() as db:
                db.info["audit"] = {"actor_kind": "system"}
                if action == "export":
                    assert data_export.work(db, settings, [store])
                    assert db.scalar(select(DataExport.state).where(DataExport.state == "Ready"))
                    send(action, "ok")
                    continue
                if action == "erase":
                    email, name = capture
                    assert personal_rows(db, email, name)
                    ticket = db.scalars(select(AccountErasure)).one()
                    when = ticket.requested_at
                    assert not full_delete.finish_accounts(
                        db, when + timedelta(days=6), settings=settings, stores=[store]
                    )
                    # Move the fixture back for both the SQL clock and the worker.
                    owner = db.get_one(Person, ticket.person_id)
                    home = db.get_one(Account, ticket.account_id)
                    owner.deleted_at = home.deleted_at = ticket.requested_at = when - timedelta(
                        days=8
                    )
                    db.commit()
                    assert full_delete.finish_accounts(db, settings=settings, stores=[store]) == 1
                    db.commit()
                    while account_deletion.deliver(db, settings, lambda *_: None):
                        pass
                    remaining = personal_rows(db, email, name)
                    if remaining:
                        raise AssertionError(sorted(remaining))
                    send(action, "ok")
                    continue
                key = UUID(capture)
                if action == "part":
                    row = db.scalars(select(CaptureFile).where(CaptureFile.capture_id == key)).one()
                    assert row.upload_id
                    part = boto3.client("s3", region_name="us-east-1").upload_part(
                        Bucket=bucket,
                        Key=row.storage_key,
                        UploadId=row.upload_id,
                        PartNumber=1,
                        Body=b"0123456789",
                    )
                    send(action, part["ETag"])
                    continue
                job = db.scalar(select(Job).where(Job.capture_id == key))
                scan = db.scalars(select(SceneScan).where(SceneScan.capture_id == key)).one()
                if action == "finish":
                    assert job is None and scan.build_job_id is None
                else:
                    assert job and job.recipe == "browser-mesh" and scan.build_job_id == job.id
                send(action, "ok")

    app.state.invite_sender = Inbox()
    server = uvicorn.Server(
        uvicorn.Config(app, uds=os.environ["JOURNEY_SOCKET"], access_log=False, log_level="error")
    )

    def serve_parent() -> None:
        try:
            worker()
        finally:
            server.should_exit = True

    threading.Thread(target=serve_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
