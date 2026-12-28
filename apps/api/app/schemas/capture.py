from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.models.enums import (
    CaptureKind,
    CaptureStatus,
    EpochPlatform,
    GeorefMethod,
    ScaleSource,
    UploadStatus,
)
from app.schemas.base import CamelModel
from app.schemas.common import Attribution, LicenseMetadata, Provenance, TemporalExtent
from app.schemas.job import JobRead

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
#: The captures `services/live_build.py` makes.
RESERVED_SLUG = re.compile(r"^live-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

#: What a capture's `metadata.upAxis` may say: the axis of the uploaded splat file that
#: points up. The same six `tools/pipeline/gaussians.UP_AXES` names, restated because
#: this schema must import without the pipeline on the path; `tests/test_capture_api.py`
#: asserts the two agree.
UP_AXES: tuple[str, ...] = ("z", "-z", "y", "-y", "x", "-x")


class CaptureBase(CamelModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    kind: CaptureKind
    device: str | None = Field(default=None, max_length=200)
    sensor: str | None = Field(default=None, max_length=120)
    captured_at: datetime | None = None
    temporal_extent: TemporalExtent | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    attribution: list[Attribution] = Field(default_factory=list)
    license: LicenseMetadata | None = None
    provenance: Provenance | None = None

    @field_validator("metadata")
    @classmethod
    def _orientation(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Refuse an orientation the pipeline would refuse, while the request is open.

        `metadata` is otherwise free-form. These keys are not: the worker hands them to
        the normalize stage, and a bad one there fails the run an hour later instead of the
        upload now.
        """
        axis = value.get("upAxis")
        if axis is not None and axis not in UP_AXES:
            raise ValueError(
                f"metadata.upAxis must be one of {', '.join(UP_AXES)} (the axis of the "
                f"uploaded file that points up), not {axis!r}"
            )
        heading = value.get("headingDeg")
        if heading is not None and (
            isinstance(heading, bool) or not isinstance(heading, int | float)
        ):
            raise ValueError("metadata.headingDeg must be a number of degrees clockwise from north")
        platform = value.get("platform")
        platforms = [p.value for p in EpochPlatform]
        if platform is not None and platform not in platforms:
            # The worker hands it to `normalize` as its `platform`, which refuses anything
            # else; refused here, it fails the upload now rather than the run later.
            raise ValueError(
                f"metadata.platform must be one of {', '.join(platforms)} (what captured "
                f"it, by survey tier), not {platform!r}"
            )
        return value


class CaptureCreate(CaptureBase):
    slug: str | None = Field(default=None, max_length=120)
    site_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "The site this capture is a new epoch of. Unset: the worker matches it "
            "spatially or makes a new site."
        ),
    )

    @field_validator("slug")
    @classmethod
    def _slug(cls, value: str | None) -> str | None:
        if value is not None and not SLUG_RE.match(value):
            raise ValueError("slug must be lowercase letters, digits and single hyphens")
        return value

    @model_validator(mode="after")
    def _site_is_not_metadata(self) -> CaptureCreate:
        # `metadata.siteId` is where the requested site is kept (captures has no column for
        # it), so it is only ever written from `siteId`, which is checked to exist.
        if "siteId" in self.metadata:
            raise ValueError("metadata.siteId is set through siteId")
        if "videoLocation" in self.metadata:
            # The worker reads it out of the uploaded video (`worker/video_gps.py`) and
            # the site join trusts it as the file's: a request does not get to claim one.
            raise ValueError("metadata.videoLocation is read from the uploaded video")
        if {"liveScan", "liveRounds"} & set(self.metadata) or RESERVED_SLUG.match(self.slug or ""):
            raise ValueError("live builds are made by the server")
        return self


class CaptureFileCreate(CamelModel):
    part_size: Literal[8388608, 16777216] | None = None
    filename: str = Field(min_length=1, max_length=500)
    content_type: str | None = Field(default=None, max_length=200)
    bytes: int | None = Field(default=None, ge=0)


class CaptureFileRead(CamelModel):
    """Read model: every field is explicit (no defaults) so the OpenAPI contract marks it
    required."""

    id: uuid.UUID
    capture_id: uuid.UUID
    filename: str
    content_type: str | None
    bytes: int | None
    checksum: str | None
    storage_key: str
    status: UploadStatus
    upload_id: str | None
    parts_total: int | None
    parts_completed: int
    created_at: datetime
    updated_at: datetime


#: What `quality.mode` and `quality.bar` may be; tools/pipeline/quality.py's MODES and BARS.
QUALITY_MODES: tuple[str, ...] = ("preview", "refine")
QUALITY_BARS: tuple[str, ...] = ("strict", "balanced", "everything")


class QualityRoi(CamelModel):
    """A sphere in the reconstruction's own (COLMAP) frame: where the cameras pointed.

    Only meaningful over the poses of the run that measured it, which is why a Refine
    re-runs that same job from `train` rather than starting a new one.
    """

    center: list[float] = Field(min_length=3, max_length=3)
    radius: float = Field(gt=0)


class QualityTip(CamelModel):
    id: str
    text: str


class QualityCounts(CamelModel):
    """Gaussians in, gaussians the bar let out, and each tier's count."""

    total: int
    kept: int
    keep: int
    context: int
    drop: int


class CaptureQuality(CamelModel):
    """The quality bar's verdict on a capture's latest finished run.

    Read model: every field is explicit so the OpenAPI contract marks it required.
    """

    job_id: uuid.UUID
    #: `preview` (a short run that forecasts) or `refine` (the full-quality pass).
    mode: str
    #: The bar asked for, and the one applied: a bar that would have left almost nothing
    #: falls back to the next looser one rather than failing the run.
    bar: str
    bar_applied: str
    #: Share of the occupied region of interest that reached the keep tier, in percent.
    keep_pct: float | None
    #: The same share, counting only keep whose accuracy was also verified against
    #: gsplat's held-out frames (the rest is kept on coverage alone). Null when accuracy
    #: was not measured, and on verdicts stored before it was.
    keep_verified_pct: float | None = None
    context_pct: float | None
    #: gsplat's own held-out frames, in dB.
    held_out_psnr: float | None
    gaussians: QualityCounts
    roi: QualityRoi | None
    tips: list[QualityTip]
    #: The median ground sampling distance in the region, in mm per pixel, when the
    #: capture had a metric scale (EXIF GPS); null otherwise.
    gsd_mm: float | None
    median_views: int | None
    #: The tier-coloured point cloud, east/north/up like the published splat.
    coverage_url: str | None


class CaptureRead(CamelModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str | None
    status: CaptureStatus
    kind: CaptureKind
    device: str | None
    sensor: str | None
    captured_at: datetime | None
    temporal_extent: TemporalExtent | None
    # How it was placed on the globe and how well, per the plan's B4. Null until a
    # georeference stage has run.
    georef_method: GeorefMethod | None
    scale_source: ScaleSource | None
    uncertainty_m: float | None
    # The quality bar's verdict on the latest finished run; null before one ran.
    quality: CaptureQuality | None
    metadata: dict[str, Any]
    attribution: list[Attribution]
    license: LicenseMetadata | None
    provenance: Provenance | None
    site_id: uuid.UUID | None
    files: list[CaptureFileRead]
    created_at: datetime
    updated_at: datetime


class PresignedPart(CamelModel):
    """One part of a multipart upload, and the URL to PUT it to.

    The uploader must read the `ETag` response header off that PUT and send it back to
    `.../complete` — which needs `ExposeHeaders: ["ETag"]` in the bucket's CORS rule
    (infra/cors/upload.json), or the header is invisible to JavaScript.
    """

    part_number: int
    url: str


class UploadWindow(CamelModel):
    """A bounded run of presigned part URLs, not the whole upload.

    A 12 GB video at 8 MiB parts is 1536 parts, about 590 KB of URLs if they were all
    presigned at once (A0's sizing), and they would start expiring long before the
    upload reached them. So the client uploads this window, then asks
    `POST /captures/{id}/files/{fileId}/parts` for the next one starting at
    `nextPartNumber`. Resuming an interrupted upload is the same call with the first
    part number the client has not confirmed.
    """

    upload_id: str
    storage_key: str
    #: Exact size of every part but the last. Slicing anywhere else fails the upload:
    #: S3 rejects a non-final part under 5 MiB.
    part_size: int
    #: Null when the client did not declare a size, in which case it uploads until its
    #: bytes run out and the part count is whatever it turned out to be.
    parts_total: int | None
    parts: list[PresignedPart]
    #: Seconds until these URLs stop working. Asking for the window again re-presigns it.
    expires_in: int
    #: Where the next window starts; null when this window reaches the last part.
    next_part_number: int | None


class CaptureFileUpload(CamelModel):
    """The registered row plus the first window of presigned parts."""

    file: CaptureFileRead
    upload: UploadWindow


class CaptureFilePartsRequest(CamelModel):
    """Ask for the window of parts starting at `firstPartNumber`.

    `count` is clamped to the server's window size; asking for 1536 parts does not get
    you 1536 parts.
    """

    first_part_number: int = Field(default=1, ge=1)
    count: int | None = Field(default=None, ge=1)


class CaptureFilePart(CamelModel):
    """A part the client has finished uploading, as S3 reported it."""

    part_number: int = Field(ge=1)
    etag: str = Field(min_length=1, max_length=128)


class CaptureFileComplete(CamelModel):
    """Finish the multipart upload. Parts may arrive in any order; they are sorted."""

    parts: list[CaptureFilePart] = Field(min_length=1)
    #: A checksum the client computed over the bytes it sent. Without one the stored
    #: checksum is S3's ETag, which for a multipart object is a digest of digests with a
    #: `-N` suffix — useful for change detection, not an MD5 of the content.
    checksum: str | None = Field(default=None, max_length=128)


class CaptureDetail(CaptureRead):
    """One capture with everything hanging off it: its files and every run over it."""

    jobs: list[JobRead]


class CaptureHandoff(CamelModel):
    """A short-lived way to hand one capture's upload to a phone.

    `qrSvg` is rendered here rather than in the browser on purpose: the console would
    otherwise grow a QR library to draw a picture of a string the server already has.
    It is a complete `<svg>` element, ready to drop into the DOM.

    The token is *not* the write token. It authorises the upload endpoints of this one
    capture and expires; see `app/services/handoff.py` for exactly what it can do.
    """

    capture_id: uuid.UUID
    #: `{publicWebBase}/upload.html#<token>` — the token is in the fragment, so it is
    #: never sent to a server, never lands in an access log, and never leaks in a Referer.
    url: str
    token: str
    expires_at: datetime
    #: Seconds until `token` stops working, for a countdown that needs no clock skew fix.
    expires_in: int
    #: When the chain of renewals ends, however often the phone refreshes its token.
    renewable_until: datetime
    qr_svg: str
