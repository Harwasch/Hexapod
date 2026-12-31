from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app.scripts import ops_watch as watch
from tests.test_db_backup import s3 as s3

NOW = datetime(2026, 4, 2, tzinfo=UTC)
HEALTHY = dict(
    erase_overdue=0,
    backup_at=NOW - timedelta(hours=26),
    webhook_failures=0,
    signins=4,
    previous=2,
    sampled_at=NOW,
)


@pytest.mark.parametrize("metric", ["compute", "storage", "transfer"])
def test_plan(metric: str) -> None:
    for used, threshold in [(69, None), (70, 70), (89, 70), (90, 90), (101, 90)]:
        counts = dict.fromkeys(["compute", "storage", "transfer"], 0)
        counts[metric] = used
        assert watch.capacity(
            watch.Plan(**counts), watch.Limits(compute=100, storage=100, transfer=100)
        ) == ([] if threshold is None else [f"{metric}-{threshold}"])


def test_provider() -> None:
    read = Mock()
    read.side_effect = lambda path: (
        {"branches": [{"logical_size": 210}, {"logical_size": 290}]}
        if path == "/branches"
        else read.return_value
    )
    read.return_value = {"project": {"compute_time_seconds": 3600, "data_transfer_bytes": 30}}
    assert watch.usage(read) == watch.Plan(compute=3600, storage=500, transfer=30)
    for bad in [None, -1, True, 1.2]:
        read.return_value["project"]["data_transfer_bytes"] = bad
        with pytest.raises(ValueError):
            watch.usage(read)
    with pytest.raises(ValueError):
        watch.Limits(compute=0, storage=2, transfer=5)


def test_signals() -> None:
    def alerts(**changes: object) -> list[str]:
        return watch.signals(watch.Sample.model_validate(HEALTHY | changes), NOW)

    assert alerts() == []
    assert alerts(erase_overdue=1) == ["erase-overdue"]
    assert alerts(backup_at=None) == ["backup-overdue"]
    assert alerts(backup_at=NOW - timedelta(hours=27)) == ["backup-overdue"]
    assert alerts(webhook_failures=1) == ["webhook-failures"]
    assert alerts(signins=5) == ["sign-in-rise"]
    assert alerts(signins=5, previous=3) == []
    assert alerts(sampled_at=NOW - timedelta(minutes=16)) == ["sample-stale"]
    assert alerts(sampled_at=NOW + timedelta(minutes=1)) == ["sample-stale"]


def test_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = Mock(return_value=True)
    sample = Mock(return_value=watch.Sample.model_validate(HEALTHY))
    plan = Mock(return_value=[])
    send = Mock()

    def run() -> int:
        return watch.run(send, probe, sample, plan, NOW)

    monkeypatch.delenv("OPS_WATCH", raising=False)
    assert run() == 0
    assert not any(x.called for x in [probe, sample, plan, send])
    monkeypatch.setenv("OPS_WATCH", "true")
    assert run() == 0 and not send.called
    probe.return_value = False
    plan.return_value = ["storage-90"]
    sample.return_value = watch.Sample.model_validate(HEALTHY | dict(webhook_failures=1))
    assert run() == 1
    assert [c.args[0] for c in send.call_args_list] == [
        "api-down",
        "webhook-failures",
        "storage-90",
    ]
    send.reset_mock()
    for f in (probe, sample, plan):
        f.side_effect = ValueError("private")
    assert run() == 1
    assert [c.args[0] for c in send.call_args_list] == [
        "api-down",
        "sample-missing",
        "plan-missing",
    ]


def test_sources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPS_WATCH", "true")
    monkeypatch.setenv("OPS_API", "https://example.com")
    monkeypatch.setenv("OPS_PLAN", '{"compute":100,"storage":500,"transfer":200}')
    monkeypatch.setenv("OPS_PROJECT", "sample")
    monkeypatch.setenv("OPS_MONITOR_KEY", uuid4().hex)
    sample = tmp_path / "sample"
    sample.write_text(watch.Sample.model_validate(HEALTHY).model_dump_json())
    monkeypatch.setenv("OPS_SAMPLE", str(sample))

    def get(url: str, **kwargs: object) -> httpx.Response:
        payload = {
            "/api/v1/health/live": {"status": "down"},
            "/api/v2/projects/sample": {
                "project": {"compute_time_seconds": 70, "data_transfer_bytes": 1}
            },
            "/api/v2/projects/sample/branches": {"branches": [{"logical_size": 450}]},
        }[httpx.URL(url).path]
        return httpx.Response(200, request=httpx.Request("GET", url), json=payload)

    monkeypatch.setattr(httpx, "get", get)
    assert watch.run(now=NOW) == 1
    assert capsys.readouterr().err.splitlines() == [
        "Teloverse alert api-down",
        "Teloverse alert compute-70",
        "Teloverse alert storage-90",
    ]
    monkeypatch.setenv("OPS_PROJECT", "../sample")
    with pytest.raises(ValueError):
        watch.check_plan()
    branches: dict[str, Any]
    for branches in (
        {"branches": []},
        {"branches": [{"logical_size": 1}], "pagination": {"cursor": "more"}},
    ):
        read = Mock(
            side_effect=[
                {"project": {"compute_time_seconds": 1, "data_transfer_bytes": 1}},
                branches,
            ]
        )
        with pytest.raises(ValueError):
            watch.usage(read)


def test_observations(db: Session, s3: Any) -> None:
    from app.models.account import GUEST_ACCOUNT_ID
    from app.scripts import ops_sample
    from tests.test_db_backup import BUCKET
    from tests.test_organization_rules import place

    assert ops_sample.backup(s3, BUCKET) is None
    s3.put_object(Bucket=BUCKET, Key="archive/sample/database.dump", Body=b"sample")
    assert ops_sample.backup(s3, BUCKET) is None
    s3.put_object(Bucket=BUCKET, Key="archive/sample/complete", Body=b"1")
    assert ops_sample.backup(s3, BUCKET)
    now = datetime.now(UTC)
    row = place(db, GUEST_ACCOUNT_ID)
    row.deleted_at = now - timedelta(days=7)
    db.flush()
    assert ops_sample.erase(db, now) == 0
    assert ops_sample.erase(db, now + timedelta(seconds=1)) == 1


def test_sample_switch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    db: Session,
    s3: Any,
) -> None:
    from contextlib import nullcontext

    from app.scripts import ops_sample
    from tests.test_db_backup import BUCKET

    monkeypatch.delenv("OPS_WATCH", raising=False)
    monkeypatch.delenv("OPS_COUNTERS", raising=False)
    assert ops_sample.main() == 0 and not capsys.readouterr().out
    monkeypatch.setenv("OPS_WATCH", "true")
    assert ops_sample.main() == 1
    counters = tmp_path / "counts"
    counters.write_text(
        watch.Counters(sampled_at=NOW, webhook_failures=1, signins=2, previous=1).model_dump_json()
    )
    monkeypatch.setenv("OPS_COUNTERS", str(counters))
    monkeypatch.setenv("OPS_ARCHIVE_BUCKET", BUCKET)
    monkeypatch.setattr(ops_sample, "archive_client", lambda: s3)
    monkeypatch.setattr(ops_sample, "get_session_factory", lambda: lambda: nullcontext(db))
    assert ops_sample.main() == 0
    sample = watch.Sample.model_validate_json(capsys.readouterr().out)
    assert sample.sampled_at == NOW and sample.webhook_failures == 1 and sample.backup_at is None
