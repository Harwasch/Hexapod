"""Resolve only server-owned cache entries in the private capture bucket."""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Capture
from app.models.enums import UploadStatus
from app.models.scene import SceneScan
from app.services import bundle_segments
from app.storage import ObjectStorage
from app.worker.pipeline_bridge import Recipe, mesh_cache

log = logging.getLogger(__name__)


def source(db: Session, storage: ObjectStorage, capture: Capture, recipe: Recipe) -> str | None:
    members = [
        (str(f.id), f.storage_key, f.checksum)
        for f in capture.files
        if f.status == UploadStatus.COMPLETE
    ]
    if not members:
        return None
    members.extend((str(i), key, None) for i, key in bundle_segments.members_for(db, capture))
    objects = []
    for identity, key, checksum in sorted(members):
        obj = storage.head_object(key)
        if not obj or not obj.etag:
            return None
        objects.append([identity, key, checksum, obj.size, obj.etag])
    revision = mesh_cache.digest([objects, recipe.to_dict(), mesh_cache.TOOLS])
    return f"{capture.id.hex}-{revision}"


def prefix(capture_id: UUID) -> str:
    """Everything kept for one capture, whichever build wrote it."""
    return f"{mesh_cache.PREFIX}{capture_id.hex}-"


def lookup(
    storage: ObjectStorage,
    scan: SceneScan,
    identity: str | None,
    days: int,
    option: str,
    *,
    verified: set[str] | None = None,
) -> dict[str, Any] | None:
    entry = scan.mesh_cache
    if not identity or not entry or scan.deleted_at or not scan.capture_id:
        return None
    try:
        if not mesh_cache.valid(entry, identity, days, time.time()):
            return None
        for key in mesh_cache.required(entry, option):
            if verified is not None and key in verified:
                continue
            expected = json.loads(storage.get_object(key + "/index.json"))
            prefix = key + "/files/"
            token = None
            actual = {}
            while True:
                page = storage.list_objects(prefix, continuation_token=token)
                actual.update({obj.key[len(prefix) :]: obj.size for obj in page.objects})
                token = page.next_continuation_token
                if not token:
                    break
            if not actual or actual != expected:
                return None
            if verified is not None:
                verified.add(key)
    except Exception:
        log.warning("Mesh cache unavailable for scan %s", scan.id)
        return None
    return entry


def sweep(storage: ObjectStorage, days: int, now: float) -> None:
    """Collect expired generations including interrupted writes and deleted visits."""
    token = None
    while True:
        page = storage.list_objects(mesh_cache.PREFIX, continuation_token=token)
        for obj in page.objects:
            stamp = obj.key.split("/")[2]
            if stamp.isdigit() and int(stamp) + days * 86400 <= now:
                storage.delete_object(obj.key)
        token = page.next_continuation_token
        if not token:
            return
