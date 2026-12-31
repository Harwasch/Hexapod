"""Optional billing boundary. Commands are staged in the caller's transaction."""

from typing import Protocol
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, CaptureFile
from app.models.account import Account
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.models.scan_request import ScanRequest
from app.models.scene import Scene, SceneScan
from app.services import entitlements, usage


class Billing(Protocol):
    def adjust(
        self, db: Session, account: Account, action: str, amount: int, reference: UUID, staff: UUID
    ) -> None:
        """Validate the account's billing reference and stage an idempotent adjustment.

        Amount is in the account currency's minor units. The provider runs after
        commit. Reject a missing, foreign or already settled reference.
        """


def adapter(request: Request) -> Billing | None:
    if request.app.state.settings.billing == "off":
        return None
    provider: Billing | None = getattr(request.app.state, "staff_billing", None)
    from app.services.adjustments import Adjustments

    settings = request.app.state.settings
    if provider is None and settings.stripe_secret_key and settings.staff_login:
        return Adjustments(settings, request.app.state.billing_client)
    return provider


def plan(request: Request, org: Account) -> str:
    resolve = getattr(entitlements, "plan_for", None)
    return str(resolve(request.app.state.settings, org)) if resolve else org.plan


def generated_bytes(request: Request, org: Account) -> int | None:
    if request.app.state.settings.billing == "off":
        return None
    size = (getattr(org, "billing_state", None) or {}).get("generated_bytes")
    return size if type(size) is int and size >= 0 else None


def stored_bytes(db: Session, owner: UUID) -> int:
    # Use billing's canonical counter when installed. The standalone API
    # also counts originals reserved by in-flight multipart uploads.
    counter = getattr(usage, "stored_bytes", None)
    if counter:
        return int(counter(db, owner))
    from app.services.captures import STALE_UPLOAD
    from app.services.request_videos import LINK_LIFE

    now = utcnow()
    files = (
        select(func.sum(CaptureFile.bytes))
        .join(Capture)
        .where(
            Capture.owner_id == owner,
            CaptureFile.status != UploadStatus.ABORTED,
            (CaptureFile.status == UploadStatus.COMPLETE)
            | (CaptureFile.updated_at >= now - STALE_UPLOAD),
        )
    )
    segments = (
        select(func.sum(BundleSegment.bytes))
        .join(SceneScan, SceneScan.id == BundleSegment.bundle_id)
        .join(Scene, Scene.id == SceneScan.scene_id)
        .where(Scene.owner_id == owner, BundleSegment.status != UploadStatus.ABORTED)
    )
    videos = select(func.sum(ScanRequest.video_bytes)).where(
        ScanRequest.owner_id == owner,
        ScanRequest.video_received_at.is_not(None)
        | (
            ScanRequest.video_upload_id.is_not(None)
            & (ScanRequest.updated_at >= now - STALE_UPLOAD)
            & (ScanRequest.created_at >= now - LINK_LIFE)
        ),
    )
    return sum(int(db.scalar(query) or 0) for query in (files, segments, videos))
