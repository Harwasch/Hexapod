import json
import os
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.db import make_engine
from app.models.account import GUEST_ACCOUNT_ID
from tests.test_db_backup import BUCKET, keys
from tests.test_db_backup import s3 as s3
from tests.test_organization_rules import place

SOURCE = "sample-input"


def test_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.scripts import archive

    run = Mock()
    monkeypatch.delenv("OPS_ARCHIVE", raising=False)
    assert archive.main(run) == 0
    run.assert_not_called()
    monkeypatch.setenv("OPS_ARCHIVE", "true")
    assert archive.main(run) == 0
    run.assert_called_once()
    run.side_effect = ValueError("private")
    assert archive.main(run) == 1


def test_writer_policy() -> None:
    policy = json.loads(Path("../../infra/ops/archive-writer.json").read_text())
    allow, deny, conditional = policy["Statement"]
    assert allow == {
        "Effect": "Allow",
        "Action": ["s3:PutObject", "s3:AbortMultipartUpload"],
        "Resource": "arn:aws:s3:::REPLACE_BUCKET/archive/*",
    }
    assert deny == {
        "Effect": "Deny",
        "Action": ["s3:Delete*", "s3:PutLifecycleConfiguration", "s3:BypassGovernanceRetention"],
        "Resource": "*",
    }
    assert conditional == {
        "Effect": "Deny",
        "Action": "s3:PutObject",
        "Resource": "arn:aws:s3:::REPLACE_BUCKET/archive/*",
        "Condition": {
            "Null": {"s3:if-none-match": "true"},
            "Bool": {"s3:ObjectCreationOperation": "true"},
        },
    }


def test_raw(s3: Any, tmp_path: Path) -> None:
    from app.scripts import archive

    s3.create_bucket(Bucket=SOURCE)
    for key in (
        "captures/sample/source/file/recording.mov",
        "captures/bundles/sample/live/file.hexseg",
        "scan-requests/sample/video.mov",
        "captures/sample/analysis/frame",
        "other",
    ):
        s3.put_object(Bucket=SOURCE, Key=key, Body=key.encode())
    writer = Mock(wraps=s3)
    reader = Mock(wraps=s3)
    assert archive.recordings(reader, SOURCE, writer, BUCKET, "archive/sample/") == 3
    for call in reader.get_object.call_args_list:
        key = call.kwargs["Key"]
        assert call.kwargs["IfMatch"] == s3.head_object(Bucket=SOURCE, Key=key)["ETag"]
    for method, _args, kwargs in writer.method_calls:
        assert method in (
            "create_multipart_upload",
            "upload_part",
            "complete_multipart_upload",
            "put_object",
        )
        if method in ("complete_multipart_upload", "put_object"):
            assert kwargs["IfNoneMatch"] == "*"
    assert len(keys(s3)) == 6
    for key in keys(s3):
        if key.endswith(".json"):
            with (tmp_path / "copy").open("w+b") as output:
                source = archive.download(s3, BUCKET, key, output)
                assert source.endswith((".mov", ".hexseg"))
                assert output.read() == source.encode()
    with pytest.raises(ValueError):
        archive.recordings(s3, SOURCE, s3, SOURCE, "archive/sample/")
    with pytest.raises(Exception, match="PreconditionFailed"):
        archive.recordings(s3, SOURCE, writer, BUCKET, "archive/sample/")


def test_failure(s3: Any, tmp_path: Path) -> None:
    from app.scripts import archive

    key = "archive/sample"
    for data, expected in [(b"", 0), (b"abc", 4)]:
        with pytest.raises(ValueError):
            archive.write(s3, BUCKET, key, BytesIO(data), "test", expected)
        assert not keys(s3)
    archive.write(s3, BUCKET, key, BytesIO(b"data"), "test", 4)
    s3.put_object(Bucket=BUCKET, Key=key, Body=b"diff")
    with pytest.raises(ValueError), (tmp_path / "data").open("w+b") as f:
        archive.download(s3, BUCKET, key + ".json", f)


def test_restore(s3: Any, engine: Engine, db: Session, tmp_path: Path) -> None:
    from app.scripts import archive

    row = place(db, GUEST_ACCOUNT_ID)
    name = "restore_" + uuid4().hex
    manifest = archive.database(
        s3, BUCKET, "archive/test/", engine.url.render_as_string(hide_password=False)
    )
    url = engine.url.set(database=name)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as admin:
        admin.exec_driver_sql(f"CREATE DATABASE {name}")
        restored = make_engine(url)
        try:
            archive.restore(s3, BUCKET, manifest, url.render_as_string(hide_password=False))
            with restored.connect() as c:
                assert (
                    c.scalar(text("select owner_id from scenes where id=:id"), {"id": row.id})
                    == GUEST_ACCOUNT_ID
                )
                assert (
                    c.scalar(text("select version_num from alembic_version")) == "0083_shared_guard"
                )
        finally:
            restored.dispose()
            admin.exec_driver_sql(f"DROP DATABASE {name}")


def test_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.scripts import archive

    for key in [
        "OPS_ARCHIVE_ACCESS",
        "OPS_ARCHIVE_SECRET",
        "OBJECT_STORAGE_ACCESS_KEY",
        "OBJECT_STORAGE_SECRET_KEY",
    ]:
        monkeypatch.setenv(key, uuid4().hex)
    monkeypatch.setenv("OBJECT_STORAGE_BUCKET", SOURCE)
    monkeypatch.setenv("OPS_ARCHIVE_BUCKET", SOURCE)
    monkeypatch.setenv("OPS_ARCHIVE_REGION", "sample")
    monkeypatch.setenv("OBJECT_STORAGE_ENDPOINT_URL", "https://example.com")
    monkeypatch.setenv("DATABASE_URL", "postgresql:///sample")
    dump = Mock()
    monkeypatch.setattr(archive, "database", dump)
    s3 = Mock()
    monkeypatch.setattr("boto3.client", s3)
    with pytest.raises(ValueError):
        archive.snapshot()
    monkeypatch.setenv("OPS_ARCHIVE_BUCKET", BUCKET)
    monkeypatch.setenv("OPS_ARCHIVE_ACCESS", os.environ["OBJECT_STORAGE_ACCESS_KEY"])
    with pytest.raises(ValueError):
        archive.snapshot()
    assert not s3.called
    monkeypatch.setenv("OPS_ARCHIVE_ACCESS", uuid4().hex)
    raw = Mock(side_effect=[ValueError(), 3])
    monkeypatch.setattr(archive, "recordings", raw)
    with pytest.raises(ValueError):
        archive.snapshot()
    s3.return_value.put_object.assert_not_called()
    archive.snapshot()
    assert dump.call_count == 2
    prefix = dump.call_args.args[2]
    assert prefix.startswith("archive/") and prefix == raw.call_args.args[-1]
    assert s3.call_args.kwargs["aws_access_key_id"] == os.environ["OPS_ARCHIVE_ACCESS"]
    s3.return_value.put_object.assert_called_once_with(
        Bucket=BUCKET, Key=prefix + "complete", Body=b"3", IfNoneMatch="*"
    )


def test_retention() -> None:
    lifecycle = json.loads(Path("../../infra/ops/archive-lifecycle.json").read_text())
    (rule,) = lifecycle["Rules"]
    assert rule["Status"] == "Enabled" and rule["Filter"] == {"Prefix": "archive/"}
    assert rule["Expiration"] == {"Days": 14}
    assert rule["NoncurrentVersionExpiration"] == {"NoncurrentDays": 1}
    assert rule["AbortIncompleteMultipartUpload"] == {"DaysAfterInitiation": 1}


def test_reject_untrusted_archive(s3: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.scripts import archive

    for name in ("unknown/sample.json", "archive/sample"):
        with pytest.raises(ValueError), (tmp_path / "body").open("w+b") as f:
            archive.download(s3, BUCKET, name, f)
    name = "archive/sample"
    archive.write(s3, BUCKET, name, BytesIO(b"data"), "sample.mov", 4)
    monkeypatch.setattr("subprocess.run", Mock(side_effect=AssertionError("unverified restore")))
    with pytest.raises(ValueError):
        archive.restore(s3, BUCKET, name + ".json", "postgresql:///sample")
    manifest = s3.get_object(Bucket=BUCKET, Key=name + ".json")["Body"].read()
    s3.put_object(
        Bucket=BUCKET, Key=name + ".json", Body=manifest.replace(b'"size": 4', b'"size": 5')
    )
    with pytest.raises(ValueError), (tmp_path / "body").open("w+b") as f:
        archive.download(s3, BUCKET, name + ".json", f)
