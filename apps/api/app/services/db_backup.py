"""A daily copy of the database in a bucket of its own, taken by the API itself.

Neon keeps a restore window of its own (point-in-time, a few days). That covers a bad
migration or a bad delete noticed quickly. It does not cover the Neon project itself
going away, a mistake noticed after the window, or a restore someone wants to rehearse
without touching production. So once a day the API streams `pg_dump --format=custom`
into a private bucket and keeps up to six weeks: `BACKUP_BUCKET` with a key of its own
when that is set, else (`BACKUP_TO_STORAGE`) the app's own private bucket. The second
survives a lost database but not a stolen app key; it is what needs no new account.

**Why the API, and not a scheduled workflow or a cron machine.** The API is the one
process that is always running (fly.toml), already holds the database URL, and is
redeployed with every release, so the copy is always taken by the release that owns the
schema. A GitHub schedule would put the database URL into a public repository's runner
for a job a day; a separate Fly cron machine keeps the image it was created with and
falls behind the schema.

**The database stays asleep.** Whether a copy is due is decided from the newest copy's
age, read from the bucket's listing: Neon is woken only for the copy itself. Two API
machines decide independently, so the copy is also taken under a Postgres advisory lock,
and the second machine to get it sees the first one's copy and stops.

**Nothing secret leaves this module.** `pg_dump` gets the password through `PGPASSWORD`,
never its argument list (which `ps` shows), connects directly rather than through Neon's
pooler (pg_dump clears its session's search_path, which a transaction-mode pooler would
hand to the API's next query), and none of its stderr is logged beyond its last line,
redacted by the process-wide log filter.

**Retention: up to 42 days.** 14 daily copies and the newest of each of the 5 weeks before
them. Short on purpose: a customer's "delete everything" has to reach the copies too, and
35 days is the promise that can be kept ("gone from backups within 35 days").

Restore: docs/OPERATIONS.md § Restore.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import IO, Any, Protocol, cast

from sqlalchemy.engine import URL, make_url

from app.config import Settings

log = logging.getLogger("twin.backup")

#: Where the copies go, in either bucket: beside the release copies that
#: scripts/prepare-worlds-land-release.py puts under operations/backups/.
PREFIX = "operations/backups/daily/"
DUMP_SUFFIX = ".dump"
#: Arbitrary, fixed: the advisory lock two API machines take before copying.
LOCK_KEY = 0x574F_4253  # "WOBS"
KEEP_DAILY = 14
KEEP_WEEKLY = 5
#: How often the scheduler looks at the newest copy's age.
CHECK_EVERY_S = 3600.0
#: Multipart parts for the streamed upload, held in the API's memory two at a time. R2
#: allows 10,000 parts, so 16 MB takes a dump up to 160 GB (the database is 0.2 GB).
PART_BYTES = 16 * 1024 * 1024


class ObjectStore(Protocol):
    """The slice of boto3's S3 client this module uses (moto's in tests)."""

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]: ...
    def upload_fileobj(self, Fileobj: Any, Bucket: str, Key: str, **kwargs: Any) -> None: ...  # noqa: N803 - boto3's names
    def put_object(self, **kwargs: Any) -> Any: ...
    def delete_objects(self, **kwargs: Any) -> Any: ...


@dataclass(frozen=True)
class Copy:
    key: str
    taken_at: datetime


@dataclass(frozen=True)
class Result:
    key: str
    bytes: int
    sha256: str
    seconds: float


def copy_key(now: datetime) -> str:
    stamp = now.astimezone(UTC)
    return f"{PREFIX}{stamp:%Y/%m}/worldops-{stamp:%Y%m%dT%H%M%SZ}{DUMP_SUFFIX}"


def parse_key(key: str) -> Copy | None:
    """The time a copy was taken, from its key; None for anything that is not a copy."""
    if not key.startswith(PREFIX) or not key.endswith(DUMP_SUFFIX):
        return None
    name = key.rsplit("/", 1)[-1][: -len(DUMP_SUFFIX)]
    try:
        taken = datetime.strptime(name, "worldops-%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return Copy(key=key, taken_at=taken)


def list_copies(client: ObjectStore, bucket: str) -> list[Copy]:
    """Every copy in the bucket, newest first."""
    found: list[Copy] = []
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": PREFIX}
        if token:
            kwargs["ContinuationToken"] = token
        page = client.list_objects_v2(**kwargs)
        for item in page.get("Contents", []):
            copy = parse_key(item["Key"])
            if copy:
                found.append(copy)
        if not page.get("IsTruncated"):
            break
        token = page.get("NextContinuationToken")
    return sorted(found, key=lambda c: c.taken_at, reverse=True)


def to_prune(copies: Iterable[Copy]) -> list[Copy]:
    """The copies retention no longer keeps: all but the newest KEEP_DAILY days (one per
    day) and, before them, the newest copy of each of KEEP_WEEKLY ISO weeks."""
    newest_first = sorted(copies, key=lambda c: c.taken_at, reverse=True)
    keep: set[str] = set()
    days: set[tuple[int, int, int]] = set()
    weeks: set[tuple[int, int]] = set()
    for copy in newest_first:
        day = copy.taken_at.timetuple()[:3]
        if len(days) < KEEP_DAILY:
            if day not in days:
                days.add(day)
                keep.add(copy.key)
            continue
        if day in days:
            continue
        week = copy.taken_at.isocalendar()[:2]
        if len(weeks) < KEEP_WEEKLY and week not in weeks:
            weeks.add(week)
            keep.add(copy.key)
    return [c for c in newest_first if c.key not in keep]


def is_due(copies: list[Copy], now: datetime, every: timedelta) -> bool:
    return not copies or now - copies[0].taken_at >= every


def direct_url(database_url: str) -> URL:
    """The database URL pg_dump connects to: libpq's scheme, and Neon's direct host
    rather than its pooler (`ep-x-pooler.region...` -> `ep-x.region...`)."""
    url = make_url(database_url).set(drivername="postgresql")
    host = url.host or ""
    if "-pooler." in host:
        url = url.set(host=host.replace("-pooler.", ".", 1))
    return url


def dump_command(url: URL) -> tuple[list[str], dict[str, str]]:
    """pg_dump's argument list and environment: everything but the password in the
    argument list's connection string, the password in PGPASSWORD."""
    password = url.password
    # `url.set(password=None)` means "leave it as it is", not "drop it".
    bare = URL.create(
        url.drivername,
        username=url.username,
        host=url.host,
        port=url.port,
        database=url.database,
        query=url.query,
    ).render_as_string(hide_password=False)
    env = {**os.environ, "PGCONNECT_TIMEOUT": "30"}
    if password is not None:
        env["PGPASSWORD"] = str(password)
    args = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-privileges",
        "--dbname",
        bare,
    ]
    return args, env


class _Hashing:
    """A read-only stream that counts and hashes what passes through it."""

    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream
        self.digest = hashlib.sha256()
        self.bytes = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._stream.read(size)
        self.digest.update(chunk)
        self.bytes += len(chunk)
        return chunk


#: Starts pg_dump: (args, env) -> a running process with stdout and stderr pipes.
Spawner = Callable[[list[str], dict[str, str]], "subprocess.Popen[bytes]"]


def _spawn(args: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
    )


def take_copy(
    client: ObjectStore,
    bucket: str,
    database_url: str,
    *,
    now: datetime,
    spawn: Spawner | None = None,
    clock: Callable[[], float] | None = None,
) -> Result:
    """Stream one pg_dump into the bucket and write its manifest beside it. A dump that
    fails is deleted, so a listing never shows a copy that would not restore."""
    tick = clock or time.monotonic
    started = tick()
    key = copy_key(now)
    args, env = dump_command(direct_url(database_url))
    process = (spawn or _spawn)(args, env)
    assert process.stdout is not None and process.stderr is not None
    stream = _Hashing(process.stdout)
    from boto3.s3.transfer import TransferConfig

    try:
        client.upload_fileobj(
            stream,
            bucket,
            key,
            Config=TransferConfig(multipart_chunksize=PART_BYTES, max_concurrency=2),
        )
    except BaseException:
        process.kill()
        process.wait()
        _delete(client, bucket, [key])
        raise
    stderr = process.stderr.read().decode("utf-8", "replace")
    code = process.wait()
    if code != 0 or stream.bytes == 0:
        _delete(client, bucket, [key])
        last = stderr.strip().splitlines()[-1:] or ["no output"]
        raise RuntimeError(f"pg_dump exited {code}: {last[0][:300]}")
    result = Result(
        key=key,
        bytes=stream.bytes,
        sha256=stream.digest.hexdigest(),
        seconds=round(tick() - started, 1),
    )
    client.put_object(
        Bucket=bucket,
        Key=key + ".json",
        Body=json.dumps(
            {
                "key": key,
                "takenAt": now.astimezone(UTC).isoformat(),
                "bytes": result.bytes,
                "sha256": result.sha256,
                "format": "pg_dump custom",
            }
        ).encode(),
        ContentType="application/json",
    )
    return result


def _delete(client: ObjectStore, bucket: str, keys: list[str]) -> None:
    for start in range(0, len(keys), 1000):
        batch = keys[start : start + 1000]
        client.delete_objects(
            Bucket=bucket,
            Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
        )


def prune(client: ObjectStore, bucket: str) -> int:
    old = to_prune(list_copies(client, bucket))
    _delete(client, bucket, [k for c in old for k in (c.key, c.key + ".json")])
    return len(old)


def backup_client(settings: Settings) -> ObjectStore:
    import boto3
    from botocore.config import Config

    endpoint = settings.object_storage_endpoint_url
    access, secret = settings.object_storage_access_key, settings.object_storage_secret_key
    if settings.backup_bucket_configured:
        endpoint = settings.backup_endpoint_url or endpoint
        access, secret = settings.backup_access_key, settings.backup_secret_key
    return cast(
        ObjectStore,
        boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            region_name=settings.object_storage_region,
            config=Config(signature_version="s3v4", retries={"max_attempts": 5}),
        ),
    )


@contextmanager
def advisory_lock(database_url: str) -> Iterator[bool]:
    """Postgres's session lock, so two API machines never copy at once: yields whether
    this one got it. Over the direct host: a session lock taken through a
    transaction-mode pooler is held by whichever server connection the pooler picked."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    url = direct_url(database_url).set(drivername=make_url(database_url).drivername)
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            got = bool(
                connection.execute(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}
                ).scalar_one()
            )
            try:
                yield got
            finally:
                if got:
                    connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
    finally:
        engine.dispose()


class Scheduler:
    """The API's backup thread: looks once an hour, copies when the newest is a day old."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: ObjectStore | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        ping: Callable[[str, str], object] | None = None,
        every_s: float = CHECK_EVERY_S,
    ) -> None:
        self._settings = settings
        self._client = client
        self._now = now
        self._every_s = every_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if ping is None:
            from app.worker.alerts import ping as send_ping

            ping = send_ping
        self._ping = ping
        url = settings.backup_check_url
        self._check = url.rstrip("/") if url else None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="db-backup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # A first look a minute after start, not at once: a deploy is busy enough.
        if self._stop.wait(60.0):
            return
        while True:
            try:
                self.run_once()
            except Exception:
                log.exception("backup: the scheduled check failed")
            if self._stop.wait(self._every_s):
                return

    def run_once(self) -> Result | None:
        """One look: copy and prune if a copy is due, else nothing. Returns the copy."""
        settings = self._settings
        bucket = settings.backup_target
        assert bucket
        client = self._client or backup_client(settings)
        self._client = client
        every = timedelta(hours=settings.backup_every_h)
        if not is_due(list_copies(client, bucket), self._now(), every):
            return None
        with advisory_lock(str(settings.database_url)) as got:
            if not got:
                log.info("backup: another machine is copying")
                return None
            # The other machine may have finished one while this one waited to look.
            if not is_due(list_copies(client, bucket), self._now(), every):
                return None
            if self._check:
                self._ping(f"{self._check}/start", "")
            try:
                result = take_copy(client, bucket, str(settings.database_url), now=self._now())
            except Exception as error:
                log.exception("backup: the copy failed")
                if self._check:
                    self._ping(f"{self._check}/fail", type(error).__name__ + ": " + str(error))
                raise
            pruned = prune(client, bucket)
        log.info(
            "backup: saved %s (%d bytes, %.0f s), pruned %d",
            result.key,
            result.bytes,
            result.seconds,
            pruned,
            extra={"backupBytes": result.bytes, "backupSeconds": result.seconds},
        )
        if self._check:
            self._ping(self._check, f"{result.key} {result.bytes} bytes sha256 {result.sha256}")
        return result
