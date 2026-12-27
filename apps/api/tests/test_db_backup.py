"""The API's daily database copy (app/services/db_backup.py)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from moto import mock_aws

from app.config import Settings
from app.services import db_backup
from app.services.db_backup import Copy, Scheduler

BUCKET = "worldops-backups-test"
DB = "postgresql+psycopg://owner:s3cret-pass@ep-cool-1-pooler.us-east-2.aws.neon.tech/twin?sslmode=require"


@pytest.fixture
def s3() -> Iterator[Any]:
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def keys(client: Any) -> list[str]:
    return sorted(o["Key"] for o in client.list_objects_v2(Bucket=BUCKET).get("Contents", []))


def fake_dump(
    body: bytes, code: int = 0, stderr: bytes = b""
) -> tuple[db_backup.Spawner, dict[str, Any]]:
    """A spawner whose 'pg_dump' prints `body` and exits `code`, recording its argv/env."""
    seen: dict[str, Any] = {}
    script = (
        f"import sys; sys.stdout.buffer.write({body!r}); "
        f"sys.stderr.buffer.write({stderr!r}); sys.exit({code})"
    )

    def spawn(args: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
        seen["args"], seen["env"] = args, env
        return subprocess.Popen(
            [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    return spawn, seen


def at(day: int, hour: int = 3) -> datetime:
    return datetime(2027, 1, 1, hour, tzinfo=UTC) + timedelta(days=day)


def test_keys_round_trip_and_ignore_other_objects() -> None:
    now = datetime(2027, 3, 4, 5, 6, 7, tzinfo=UTC)
    key = db_backup.copy_key(now)
    assert key == "operations/backups/daily/2027/03/worldops-20270304T050607Z.dump"
    assert db_backup.parse_key(key) == Copy(key=key, taken_at=now)
    assert db_backup.parse_key(key + ".json") is None
    assert db_backup.parse_key("operations/backups/daily/2027/03/notes.dump") is None
    assert db_backup.parse_key("models/x.dump") is None


def test_retention_keeps_14_days_then_5_weeks() -> None:
    # 100 days of copies, two a day (a retried copy the same day).
    copies = [Copy(db_backup.copy_key(at(d, h)), at(d, h)) for d in range(100) for h in (3, 9)]
    pruned = {c.key for c in db_backup.to_prune(copies)}
    kept = sorted((c for c in copies if c.key not in pruned), key=lambda c: c.taken_at)
    assert len(kept) == 14 + 5
    newest = at(99, 9)
    # The 14 newest days, one copy each: the newest of that day.
    assert [c.taken_at for c in kept[-14:]] == [at(d, 9) for d in range(86, 100)]
    # Nothing older than 14 days plus 5 weeks (and the week the daily copies end in).
    assert newest - kept[0].taken_at <= timedelta(days=14 + 6 * 7)
    weeks = {c.taken_at.isocalendar()[:2] for c in kept[:5]}
    assert len(weeks) == 5


def test_retention_keeps_everything_while_young() -> None:
    copies = [Copy(db_backup.copy_key(at(d)), at(d)) for d in range(10)]
    assert db_backup.to_prune(copies) == []


def test_due_when_empty_or_a_day_old() -> None:
    every = timedelta(hours=24)
    assert db_backup.is_due([], at(0), every)
    newest = [Copy("k", at(0))]
    assert not db_backup.is_due(newest, at(0) + timedelta(hours=23), every)
    assert db_backup.is_due(newest, at(1), every)


def test_dump_uses_direct_host_and_keeps_password_out_of_argv() -> None:
    args, env = db_backup.dump_command(db_backup.direct_url(DB))
    joined = " ".join(args)
    assert "s3cret-pass" not in joined
    assert env["PGPASSWORD"] == "s3cret-pass"
    assert "ep-cool-1.us-east-2.aws.neon.tech" in joined
    assert "-pooler" not in joined
    assert joined.split("--dbname ")[1].startswith("postgresql://owner@")
    assert "sslmode=require" in joined
    assert "--format=custom" in args


def test_take_copy_streams_hashes_and_writes_manifest(s3: Any) -> None:
    body = b"PGDMP" + bytes(range(256)) * 50
    spawn, seen = fake_dump(body)
    result = db_backup.take_copy(s3, BUCKET, DB, now=at(0), spawn=spawn)
    assert keys(s3) == [result.key, result.key + ".json"]
    assert s3.get_object(Bucket=BUCKET, Key=result.key)["Body"].read() == body
    assert result.bytes == len(body)
    import hashlib
    import json

    manifest = json.loads(s3.get_object(Bucket=BUCKET, Key=result.key + ".json")["Body"].read())
    assert manifest["sha256"] == hashlib.sha256(body).hexdigest() == result.sha256
    assert "s3cret-pass" not in " ".join(seen["args"])


@pytest.mark.parametrize("body,code", [(b"PGDMP partial", 1), (b"", 0)])
def test_a_failed_dump_leaves_no_copy(s3: Any, body: bytes, code: int) -> None:
    spawn, _ = fake_dump(body, code, stderr=b"pg_dump: error: connection failed\n")
    with pytest.raises(RuntimeError, match="pg_dump exited"):
        db_backup.take_copy(s3, BUCKET, DB, now=at(0), spawn=spawn)
    assert keys(s3) == []


def settings(**extra: Any) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL=DB,
        backup_bucket=BUCKET,
        backup_access_key="AKIAEXAMPLEEXAMPLE",
        backup_secret_key="secret-example-secret-example",
        backup_endpoint_url="https://example.r2.cloudflarestorage.com",
        **extra,
    )


@contextmanager
def lock(got: bool) -> Iterator[bool]:
    yield got


def test_scheduler_copies_when_due_pings_and_prunes(
    s3: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for d in range(30):
        s3.put_object(Bucket=BUCKET, Key=db_backup.copy_key(at(d)), Body=b"x")
    monkeypatch.setattr(db_backup, "advisory_lock", lambda url: lock(True))
    spawn, _ = fake_dump(b"PGDMP new")
    monkeypatch.setattr(db_backup, "_spawn", spawn)
    pings: list[str] = []
    scheduler = Scheduler(
        settings(backup_check_url="https://hc-ping.com/abcdef0123456789"),
        client=s3,
        now=lambda: at(30, 4),
        ping=lambda url, body: pings.append(url),
    )
    result = scheduler.run_once()
    assert result is not None
    assert pings == [
        "https://hc-ping.com/abcdef0123456789/start",
        "https://hc-ping.com/abcdef0123456789",
    ]
    copies = db_backup.list_copies(s3, BUCKET)
    assert copies[0].key == result.key
    assert len(copies) <= 14 + 5
    # Not due again an hour later.
    scheduler._now = lambda: at(30, 5)
    assert scheduler.run_once() is None


def test_scheduler_waits_for_the_other_machine(s3: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_backup, "advisory_lock", lambda url: lock(False))
    pings: list[str] = []
    scheduler = Scheduler(
        settings(), client=s3, now=lambda: at(0), ping=lambda u, b: pings.append(u)
    )
    assert scheduler.run_once() is None
    assert keys(s3) == [] and pings == []


def test_scheduler_reports_a_failure(s3: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_backup, "advisory_lock", lambda url: lock(True))
    spawn, _ = fake_dump(b"", 1, b"pg_dump: error: server version mismatch\n")
    monkeypatch.setattr(db_backup, "_spawn", spawn)
    pings: list[tuple[str, str]] = []
    scheduler = Scheduler(
        settings(backup_check_url="https://hc-ping.com/abcdef0123456789"),
        client=s3,
        now=lambda: at(0),
        ping=lambda u, b: pings.append((u, b)),
    )
    with pytest.raises(RuntimeError):
        scheduler.run_once()
    assert pings[-1][0].endswith("/fail")
    assert "server version mismatch" in pings[-1][1]


def test_staging_keeps_production_guards() -> None:
    staging = Settings(_env_file=None, APP_ENV="staging")
    assert staging.is_production and staging.is_staging
    assert not Settings(_env_file=None, APP_ENV="development").is_production


def test_where_copies_go() -> None:
    """A bucket of their own when it has a key; else the private bucket, only if asked."""
    app_storage = {
        "object_storage_endpoint_url": "https://app.r2.example",
        "object_storage_bucket": "private",
        "object_storage_public_bucket": "public",
        "object_storage_access_key": "app-key-example",
        "object_storage_secret_key": "app-secret-example",
    }
    bare = {"backup_bucket": None, "backup_to_storage": False}
    base = settings().model_copy(update=app_storage)
    assert base.backup_target == BUCKET
    assert base.model_copy(update=bare).backup_target is None
    shared = base.model_copy(update=bare | {"backup_to_storage": True})
    assert shared.backup_target == "private"

    def key(chosen: Settings) -> str:
        client: Any = db_backup.backup_client(chosen)
        return str(client._request_signer._credentials.access_key)

    assert key(shared) == "app-key-example"
    assert key(base) == "AKIAEXAMPLEEXAMPLE"


def test_backup_secrets_are_redacted() -> None:
    from app.observability import Redactor

    redact = Redactor.for_settings(
        settings(backup_check_url="https://hc-ping.com/abcdef0123456789")
    )
    line = redact(
        "secret-example-secret-example AKIAEXAMPLEEXAMPLE https://hc-ping.com/abcdef0123456789/fail"
    )
    assert "secret-example" not in line and "AKIAEXAMPLE" not in line and "abcdef0123" not in line


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump is not installed")
def test_a_real_dump_restores(s3: Any) -> None:
    """Against TEST_DATABASE_URL: the copy is a dump pg_restore can read."""
    from tests.conftest import TEST_DATABASE_URL

    try:
        import psycopg

        psycopg.connect(
            db_backup.direct_url(TEST_DATABASE_URL).render_as_string(hide_password=False),
            connect_timeout=3,
        ).close()
    except Exception:
        pytest.skip("no test database")
    result = db_backup.take_copy(s3, BUCKET, TEST_DATABASE_URL, now=at(0))
    data = s3.get_object(Bucket=BUCKET, Key=result.key)["Body"].read()
    listing = subprocess.run(
        ["pg_restore", "--list"], input=data, capture_output=True, check=True
    ).stdout.decode()
    assert "TABLE" in listing
    # And the lock: a second machine is refused while the first holds it.
    with (
        db_backup.advisory_lock(TEST_DATABASE_URL) as first,
        db_backup.advisory_lock(TEST_DATABASE_URL) as second,
    ):
        assert first and not second


def test_the_worker_starts_sentry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build errors reach Sentry too, not only the API's."""
    import app.worker.__main__ as worker_main

    started: list[Settings] = []
    monkeypatch.setattr(worker_main, "init_sentry", started.append)

    class Stub:
        worker_id, slots = "w", 1

        @classmethod
        def from_settings(cls) -> Stub:
            return cls()

        def reap_abandoned(self) -> None: ...

        def run_one(self) -> None: ...

    monkeypatch.setattr(worker_main, "Worker", Stub)
    assert worker_main.main(["--once"]) == 0
    assert len(started) == 1
