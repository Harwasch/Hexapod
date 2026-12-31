"""Run the ordinary app in a fresh local database with a directory for uploads."""

import hashlib
import json
import os
import secrets
import shutil
import time
from pathlib import Path

import uvicorn
from fastapi import HTTPException, Request, Response

from app.main import app
from app.services import drone_mission
from app.storage import get_storage
from app.storage.base import StoredObject

REPLIES = [
    json.loads(line)
    for line in Path(__file__).with_name("recordings.jsonl").read_text().splitlines()
]


def replay(settings, turn):
    prompt = json.loads(turn["content"])
    for row in REPLIES:
        if row["in"].startswith(
            '{"instruction":' + json.dumps(prompt["instruction"]) + ","
        ):
            result = row["out"].copy()
            if result["action"] == "ask":
                result["ids"] = [prompt["moment"]["target"]]
            return result, 0
    raise ValueError("No such recording")


class Directory:
    """Local multipart backend. Opaque one-time URLs only, with no path from the requester."""

    name = "directory"
    available = True
    bucket = "local"

    def __init__(self, root, origin):
        self.root = root
        self.origin = origin
        self.uploads = {}
        self.urls = {}

    def create_multipart(self, key, content_type):
        uid = secrets.token_hex()
        (self.root / uid).mkdir()
        self.uploads[uid] = (key, content_type)
        return uid

    def presign_part(self, key, uid, number, *, expires_in):
        if self.uploads[uid][0] != key:
            raise ValueError("Wrong file")
        ticket = secrets.token_hex()
        self.urls[ticket] = (
            self.root / uid / str(number),
            time.monotonic() + expires_in,
        )
        return f"{self.origin}/part/{ticket}"

    async def write(self, ticket: str, request: Request):
        path, expires = self.urls.pop(ticket, (None, 0))
        if path is None or time.monotonic() >= expires:
            raise HTTPException(404)
        data = await request.body()
        path.write_bytes(data)
        return Response(headers={"ETag": hashlib.sha256(data).hexdigest()})

    def complete_multipart(self, key, uid, parts):
        expected, mime = self.uploads[uid]
        if key != expected:
            raise ValueError("Wrong upload")
        path = self.root / uid
        result = path / "capture.hexcap"
        with (path / "partial").open("wb") as out:
            for i, part in enumerate(parts, 1):
                data = (path / str(i)).read_bytes()
                if (
                    i != part.part_number
                    or hashlib.sha256(data).hexdigest() != part.etag
                ):
                    raise ValueError("Part mismatch")
                out.write(data)
        (path / "partial").replace(result)
        for i in range(len(parts)):
            (path / str(i + 1)).unlink()
        return StoredObject(key, result.as_uri(), mime, result.stat().st_size)

    def has_parts(self, key, uid):
        return any((self.root / uid).iterdir())

    def abort_multipart(self, key, uid):
        if self.uploads.pop(uid)[0] == key:
            shutil.rmtree(self.root / uid)


if __name__ == "__main__":
    port = int(os.environ["DRONE_API_PORT"])
    store = Directory(Path.cwd(), f"http://127.0.0.1:{port}")
    app.dependency_overrides[get_storage] = lambda: store
    app.put("/part/{ticket}")(store.write)
    drone_mission.call = replay
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)
