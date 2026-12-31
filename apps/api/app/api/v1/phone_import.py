"""One confirmed move of a standalone phone bundle into the selected organization."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import StrictBool, field_validator
from sqlalchemy import select, text

from app.api.deps import DbSession, SettingsDep
from app.api.gate import lock_member
from app.api.v1.account import SignedIn
from app.models import BundleSegment, Capture, CaptureDevice
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.privacy import Consent
from app.models.scene import SceneScan
from app.schemas.base import CamelModel
from app.services import audit, capture_bundles, consents, phone_access, phone_device, usage
from app.services.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/guest-scans", tags=["places"])


class ImportedRecording(CamelModel):
    capture_id: UUID


class ImportRecording(ImportedRecording):
    organization_id: UUID
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm import.")
        return value


@router.post("/import")
def import_recording(
    value: ImportRecording, request: Request, db: DbSession, settings: SettingsDep, caller: SignedIn
) -> ImportedRecording:
    device = phone_device.device_hash(request)
    org = lock_member(db, caller)
    if org.id != value.organization_id:
        raise ForbiddenError("Choose the same organization.")
    missing = NotFoundError("capture", value.capture_id)
    if not device:
        raise missing
    # Serialize with registration and retries using the key used by capture_bundles.begin.
    slug = db.scalar(select(Capture.slug).where(Capture.id == value.capture_id))
    if not slug or not slug.startswith("hex-"):
        raise missing
    try:
        bundle_id = UUID(slug[4:])
    except ValueError:
        raise missing from None
    key = int.from_bytes(bundle_id.bytes[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    row = db.scalar(
        select(Capture)
        .join(CaptureDevice)
        .where(
            Capture.id == value.capture_id,
            Capture.slug == f"hex-{bundle_id}",
            Capture.owner_id == FOUNDER_ACCOUNT_ID,
            CaptureDevice.device_hash == device,
            Capture.site_id.is_(None),
            Capture.recording_expired_at.is_(None),
            select(Consent.id)
            .where(
                Consent.guest_capture_id == Capture.id,
                Consent.document == consents.RECORDING,
                Consent.surface == "phone",
                Consent.withdrawn_at.is_(None),
            )
            .exists(),
        )
        .with_for_update()
    )
    if row is None:
        raise missing
    meta = dict(row.metadata_)
    if (
        meta.get("origin") != phone_access.ORIGIN
        or meta.get("bundleFormat") not in capture_bundles.FORMATS
        or meta.get("siteId")
        or meta.get("liveScan")
        or db.scalar(
            select(SceneScan.id).where(
                (SceneScan.capture_id == row.id) | (SceneScan.id == bundle_id)
            )
        )
        or db.scalar(
            select(BundleSegment.id).where(
                BundleSegment.bundle_id == bundle_id,
                BundleSegment.device_hash.is_distinct_from(device),
            )
        )
    ):
        raise missing
    usage.spend(db, settings, org.id, "scan")
    del meta["origin"]
    row.metadata_ = meta
    row.owner_id = org.id
    db.flush()
    usage.admit_storage(db, org.id, 0)
    audit.record(db, org.id, "recording.imported", row.id)
    db.commit()
    return ImportedRecording(capture_id=value.capture_id)
