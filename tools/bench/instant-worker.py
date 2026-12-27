"""Replay the Swift detail trace through buildup, with a local batch sink."""

import asyncio
import base64
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from buildup.mesh import MeshArchive


class LocalWriter:
    """Commit each complete batch to a temporary file in place of the HTTP API."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.execute("create table chunks (id text primary key, payload text)")
        self.writes: list[float] = []

    async def batch(self, values: list[dict]) -> list[dict]:
        start = time.perf_counter()
        with self.db:
            self.db.executemany(
                "insert into chunks values (?, ?)",
                [(v["element"]["id"], json.dumps(v)) for v in values],
            )
        self.writes.append((time.perf_counter() - start) * 1000)
        return [{"version": 1} for _ in values]


async def replay(messages: list[dict], db: sqlite3.Connection) -> dict:
    writer = LocalWriter(db)
    archive = MeshArchive(writer)
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        task = asyncio.create_task(archive.run())
        start = time.monotonic() - messages[0]["sent"] / 1000
        try:
            for message in messages:
                await asyncio.sleep(start + message["sent"] / 1000 - time.monotonic())
                archive.offer("room", base64.b64decode(message["body"]))
            async with asyncio.timeout(5):
                while archive.pending:
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    lag = [json.loads(line)["lagMs"] for line in log.getvalue().splitlines()]
    assert len(lag) == 95
    return {"batchWrite": writer.writes, "receiptToSave": lag}


trace = json.loads(Path(sys.argv[1]).read_text())[sys.argv[2]]
detail = [message for message in trace["messages"] if not message["preview"]]
with (
    tempfile.TemporaryDirectory() as directory,
    contextlib.closing(sqlite3.connect(Path(directory) / "mesh.db")) as connection,
):
    print(json.dumps(asyncio.run(replay(detail, connection))))
