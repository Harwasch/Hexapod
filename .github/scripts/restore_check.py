"""Restore the newest database copy into a throwaway PostGIS and check it.

Run by deploy-staging.yml (target restore-check) against its PostGIS service container.
A copy nobody has restored is a hope, not a backup: this is the proof, and the steps
are the same ones a real restore takes (docs/OPERATIONS.md § Restore).

Prints counts only, never a row: the repository is public.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PREFIX = "operations/backups/daily/"
#: The app's own tables, and Neon Auth's: who the customers are.
SCHEMAS = ("public", "neon_auth")
TARGET = "postgresql://restore@localhost:5432/restore"


def aws(*args: str) -> str:
    endpoint = os.environ["BACKUP_ENDPOINT_URL"]
    result = subprocess.run(
        ["aws", "--endpoint-url", endpoint, *args], capture_output=True, text=True
    )
    if result.returncode:
        raise SystemExit(f"aws {args[0]} {args[1]} failed (exit {result.returncode})")
    return result.stdout


def newest(listing: list[dict]) -> str:
    dumps = sorted(o["Key"] for o in listing if o["Key"].endswith(".dump"))
    if not dumps:
        raise SystemExit("The backup bucket holds no database copy")
    # Keys sort by time: .../YYYY/MM/worldops-YYYYMMDDTHHMMSSZ.dump.
    return dumps[-1]


def psql(sql: str) -> str:
    return subprocess.run(
        ["psql", TARGET, "-At", "-c", sql], capture_output=True, text=True, check=True
    ).stdout.strip()


def count(schema: str) -> tuple[int, int]:
    """(tables, rows). The rows come from the ANALYZE just before, so they are close."""
    tables = psql(f"SELECT count(*) FROM pg_tables WHERE schemaname = '{schema}'")
    rows = psql(
        "SELECT coalesce(sum(n_live_tup), 0) FROM pg_stat_user_tables "
        f"WHERE schemaname = '{schema}'"
    )
    return int(tables), int(rows or 0)


def complete(found: dict[str, tuple[int, int]], version: str) -> None:
    if found["public"][0] < 10 or not version:
        raise SystemExit("The restore is missing most of the schema")
    if not found["neon_auth"][0]:
        # Without these every customer's places come back with nobody able to open them.
        raise SystemExit("The restore is missing the sign-in accounts (neon_auth)")


def main() -> int:
    bucket = os.environ["BACKUP_BUCKET"]
    listing = json.loads(
        aws("s3api", "list-objects-v2", "--bucket", bucket, "--prefix", PREFIX, "--output", "json")
        or "{}"
    ).get("Contents", [])
    key = newest(listing)
    print(f"newest copy: {key}")
    with tempfile.TemporaryDirectory() as directory:
        dump, manifest = Path(directory) / "db.dump", Path(directory) / "db.json"
        aws("s3", "cp", f"s3://{bucket}/{key}", str(dump), "--only-show-errors")
        aws("s3", "cp", f"s3://{bucket}/{key}.json", str(manifest), "--only-show-errors")
        expected = json.loads(manifest.read_text())["sha256"]
        with dump.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != expected:
            raise SystemExit("The copy does not match its manifest's sha256")
        print(f"sha256 matches ({dump.stat().st_size} bytes)")
        restored = subprocess.run(
            [
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "--single-transaction",
                "--exit-on-error",
                "--dbname",
                TARGET,
                str(dump),
            ],
            capture_output=True,
            text=True,
        )
        if restored.returncode:
            # pg_restore's own lines name objects, not data; still, only the last few.
            for line in restored.stderr.splitlines()[-5:]:
                print(line[:300])
            raise SystemExit(f"pg_restore failed (exit {restored.returncode})")
    psql("ANALYZE")
    version = psql("SELECT version_num FROM alembic_version")
    found = {schema: count(schema) for schema in SCHEMAS}
    for schema, (tables, rows) in found.items():
        print(f"restored {schema}: {tables} tables, about {rows} rows")
    print(f"migration {version}")
    complete(found, version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
