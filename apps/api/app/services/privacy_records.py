"""Staff fulfilment for visitor submissions. Email is a filter, never a credential."""

import json
import tempfile
import zipfile
from collections.abc import Iterator, Sequence
from contextlib import closing
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Report, ScanRequest
from app.models.account import GUEST_ACCOUNT_ID
from app.services import audit, full_delete
from app.services.errors import ConflictError
from app.storage import ObjectStorage


def find(db: Session, email: str, action: str) -> tuple[list[ScanRequest], list[Report]]:
    requests = list(
        db.scalars(
            select(ScanRequest)
            .where(func.lower(ScanRequest.email) == email)
            .order_by(ScanRequest.id)
            .with_for_update()
        )
    )
    reports = list(
        db.scalars(
            select(Report)
            .where(func.lower(Report.email) == email)
            .order_by(Report.id)
            .with_for_update()
        )
    )
    for row in requests:
        audit.record(db, row.owner_id or GUEST_ACCOUNT_ID, "request." + action, row.id)
    for report in reports:
        audit.record(db, GUEST_ACCOUNT_ID, "report." + action, report.id)
    if not requests and not reports:
        audit.record(db, GUEST_ACCOUNT_ID, "records." + action, None)
    return requests, reports


def details(
    db: Session, requests: Sequence[ScanRequest], reports: Sequence[Report]
) -> dict[str, Any]:
    return {
        "reports": [
            {
                "id": r.id,
                "place": r.place,
                "reason": r.reason,
                "email": r.email,
                "createdAt": r.created_at,
            }
            for r in reports
        ],
        "requests": [
            {
                "id": q.id,
                "name": q.name,
                "email": q.email,
                "notes": q.notes,
                "createdAt": q.created_at,
                "parcelIds": q.parcel_ids,
                "videoReceivedAt": q.video_received_at,
                "boundary": json.loads(
                    db.execute(select(func.ST_AsGeoJSON(q.boundary))).scalar_one()
                )
                if q.boundary is not None
                else q.raw_outline,
            }
            for q in requests
        ],
    }


def videos(storage: ObjectStorage, row: ScanRequest) -> Iterator[str]:
    prefix = f"scan-requests/{row.id}/"
    if row.video_received_at and row.video_key:
        if not row.video_key.startswith(prefix) or ".." in row.video_key or "\\" in row.video_key:
            raise ConflictError("Unexpected video location.")
        yield row.video_key


def archive(
    storage: ObjectStorage, data: dict[str, Any], requests: Sequence[ScanRequest]
) -> BinaryIO:
    file = tempfile.TemporaryFile()  # noqa: SIM115 - chunks owns it after return
    try:
        with zipfile.ZipFile(file, "w") as z:
            z.writestr("records.json", json.dumps(data, default=str))
            for row in requests:
                for key in videos(storage, row):
                    with (
                        closing(storage.open_object(key)) as body,
                        z.open(key, "w", force_zip64=True) as out,
                    ):
                        while chunk := body.read(256 * 1024):
                            out.write(chunk)
        file.seek(0)
        return file
    except BaseException:
        file.close()
        raise


def chunks(file: BinaryIO) -> Iterator[bytes]:
    with file:
        while data := file.read(256 * 1024):
            yield data


def remove(db: Session, storage: ObjectStorage, requests: list[ScanRequest], email: str) -> None:
    if full_delete.erase_requests(db, requests, [storage], receipts=True) is None:
        raise ConflictError("Request cleanup incomplete.")
    full_delete.erase_reports(db, {email})
