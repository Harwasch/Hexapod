"""Independent, append-only daily archive. See docs/ACCOUNT_OPERATIONS.md for the IAM boundary."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from typing import Any, BinaryIO
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError

from app.db import make_engine
from app.scripts import tenant_security
from app.services.db_backup import PART_BYTES, direct_url, dump_command


def write(
    writer: Any,
    bucket: str,
    key: str,
    body: BinaryIO,
    source: str,
    expected: int,
    *,
    recording: bool = False,
) -> None:
    dest = dict(Bucket=bucket, Key=key)
    if recording and expected == 0:
        if body.read(1):
            raise ValueError("Inconsistent recording size")
        writer.put_object(**dest, Body=b"", IfNoneMatch="*")
        manifest(writer, bucket, key, source, 0, hashlib.sha256().hexdigest())
        return
    upload = writer.create_multipart_upload(**dest)["UploadId"]
    parts: list[dict[str, Any]] = []
    digest = hashlib.sha256()
    size = 0
    try:
        while data := body.read(PART_BYTES):
            number = len(parts) + 1
            digest.update(data)
            size += len(data)
            result = writer.upload_part(**dest, UploadId=upload, PartNumber=number, Body=data)
            parts.append(dict(ETag=result["ETag"], PartNumber=number))
        if not size or size != expected:
            raise ValueError("Incomplete archive")
        writer.complete_multipart_upload(
            **dest, UploadId=upload, MultipartUpload={"Parts": parts}, IfNoneMatch="*"
        )
    except BaseException:
        writer.abort_multipart_upload(**dest, UploadId=upload)
        raise
    manifest(writer, bucket, key, source, size, digest.hexdigest())


def manifest(writer: Any, bucket: str, key: str, source: str, size: int, checksum: str) -> None:
    writer.put_object(
        Bucket=bucket,
        Key=key + ".json",
        IfNoneMatch="*",
        Body=json.dumps(dict(source=source, size=size, sha256=checksum)).encode(),
    )


def recordings(reader: Any, source: str, writer: Any, bucket: str, prefix: str) -> int:
    if source == bucket:
        raise ValueError("Separate archive bucket required")
    count = 0
    for root in ("captures/", "scan-requests/"):
        for page in reader.get_paginator("list_objects_v2").paginate(Bucket=source, Prefix=root):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if not (
                    "/source/" in key or key.startswith(("captures/bundles/", "scan-requests/"))
                ):
                    continue
                name = prefix + hashlib.sha256(key.encode()).hexdigest()
                for attempt in range(3):
                    try:
                        if attempt:
                            obj = reader.head_object(Bucket=source, Key=key)
                        result = reader.get_object(Bucket=source, Key=key, IfMatch=obj["ETag"])
                    except ClientError as error:
                        code = error.response["Error"]["Code"]
                        if code in {"NoSuchKey", "404"}:
                            writer.put_object(
                                Bucket=bucket, Key=name + ".vanished", Body=b"1", IfNoneMatch="*"
                            )
                            break
                        if code in {"PreconditionFailed", "412"} and attempt < 2:
                            continue
                        raise
                    with closing(result["Body"]) as body:
                        expected = obj["ContentLength"] if attempt else obj["Size"]
                        write(writer, bucket, name, body, key, expected, recording=True)
                    count += 1
                    break
    return count


def database(writer: Any, bucket: str, prefix: str, url: str) -> str:
    args, env = dump_command(direct_url(url))
    # PostGIS owns this catalogue. The extension administrator supplies it on both sides.
    args.insert(1, "--exclude-table-data=public.spatial_ref_sys")
    key = prefix + "database.dump"
    with tempfile.TemporaryFile() as f:
        subprocess.run(args, env=env, stdout=f, stderr=subprocess.DEVNULL, check=True)  # noqa: S603
        size = f.tell()
        f.seek(0)
        write(writer, bucket, key, f, "pg_dump", size)
    return key + ".json"


def download(reader: Any, bucket: str, manifest: str, output: BinaryIO) -> str:
    if not manifest.startswith("archive/") or not manifest.endswith(".json"):
        raise ValueError("Expected archive manifest")
    with closing(reader.get_object(Bucket=bucket, Key=manifest)["Body"]) as metadata:
        info = json.load(metadata)
    digest = hashlib.sha256()
    with closing(reader.get_object(Bucket=bucket, Key=manifest[:-5])["Body"]) as body:
        while data := body.read(PART_BYTES):
            output.write(data)
            digest.update(data)
    if output.tell() != info["size"] or digest.hexdigest() != info["sha256"]:
        raise ValueError("Archive checksum mismatch")
    output.seek(0)
    return str(info["source"])


def restore(reader: Any, bucket: str, manifest: str, url: str) -> None:
    args, env = dump_command(direct_url(url))
    with tempfile.TemporaryFile() as f:
        if download(reader, bucket, manifest, f) != "pg_dump":
            raise ValueError("Expected a database archive")
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [  # noqa: S607 - operator-provided Postgres tools
                "pg_restore",
                "--single-transaction",
                "--no-owner",
                "--no-privileges",
                "--no-comments",
                "--dbname",
                args[-1],
            ],
            env=env,
            stdin=f,
            stderr=subprocess.DEVNULL,
            check=True,
        )

    # Restore only into quarantine. pg_restore omits ACLs, including function ACLs.
    engine = make_engine(direct_url(url).set(drivername="postgresql+psycopg"))
    try:
        with engine.begin() as c:
            if c.exec_driver_sql(
                "SELECT relrowsecurity FROM pg_class WHERE oid='public.scenes'::regclass"
            ).scalar_one():
                tenant_security.uninstall(c)
                tenant_security.install(c)
    finally:
        engine.dispose()


def archive_client() -> Any:
    return boto3.client(
        "s3",
        region_name=os.environ["OPS_ARCHIVE_REGION"],
        aws_access_key_id=os.environ["OPS_ARCHIVE_ACCESS"],
        aws_secret_access_key=os.environ["OPS_ARCHIVE_SECRET"],
    )


def snapshot() -> None:
    bucket = os.environ["OPS_ARCHIVE_BUCKET"]
    source = os.environ["OBJECT_STORAGE_BUCKET"]
    if (
        bucket == source
        or os.environ["OPS_ARCHIVE_ACCESS"] == os.environ["OBJECT_STORAGE_ACCESS_KEY"]
    ):
        raise ValueError("Separate archive key and bucket required")
    reader = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.getenv("OBJECT_STORAGE_REGION", "auto"),
    )
    writer = archive_client()
    prefix = f"archive/{datetime.now(UTC):%Y%m%d}/{uuid4().hex}/"
    database(writer, bucket, prefix, os.environ["DATABASE_URL"])
    count = recordings(reader, source, writer, bucket, prefix)
    writer.put_object(
        Bucket=bucket, Key=prefix + "complete", Body=str(count).encode(), IfNoneMatch="*"
    )


def main(run: Callable[[], None] = snapshot) -> int:
    if os.getenv("OPS_ARCHIVE") != "true":
        return 0
    try:
        run()
        return 0
    except Exception:
        sys.stderr.write("Archive failed\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
