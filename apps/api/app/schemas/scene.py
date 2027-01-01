from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BeforeValidator,
    Field,
    FiniteFloat,
    StrictBool,
    StringConstraints,
)

from app.schemas.base import CamelModel
from app.schemas.capture import UploadWindow

Name = Annotated[str, Field(min_length=1, max_length=160)]
Pose = Annotated[list[FiniteFloat], Field(min_length=7, max_length=7)]


class SceneCreate(CamelModel):
    name: Name
    capture_id: UUID | None = None
    scan_id: UUID | None = None


# "auto": the automatic photo-mesh build (no choice after Stop). Build 57 phones still
# send fast/high/max and keep today's behaviour.
Quality = Literal["fast", "high", "max", "auto"]


class ScanRead(CamelModel):
    id: UUID
    sensor_id: UUID | None
    started_at: AwareDatetime
    stopped_at: AwareDatetime | None
    capture_id: UUID | None
    quality: Quality | None
    build_job_id: UUID | None
    pose: Pose
    result: str
    method: str
    residuals: dict[str, FiniteFloat]
    # One place, many scenes. Defaults keep older rows and fixtures valid.
    scene_group: UUID | None = None
    # A row not yet flushed has no column default: a measured scan.
    placement: Annotated[
        Literal["locked", "relocalized", "hand", "approximate"],
        BeforeValidator(lambda value: value or "locked"),
    ] = "locked"
    uncertainty_m: FiniteFloat | None = None
    uncertainty_deg: FiniteFloat | None = None


class ScanStop(CamelModel):
    stopped_at: AwareDatetime | None = None


class ScanBuild(CamelModel):
    scan_id: UUID | None = None
    sensor_id: UUID | None = None
    # Omitted: "auto", the automatic textured mesh build.
    quality: Quality = "auto"
    # Omitted: the place's setting stays as it is.
    keep_improving: bool | None = None


class PlaceUpdate(CamelModel):
    keep_improving: bool


class SceneRead(SceneCreate):
    upgrade_quality: Literal["high", "max"] | None = None
    # Only on GET /scenes?deleted=true rows. Restore until deletedAt + 7 days.
    deleted_at: AwareDatetime | None = None
    restore_until: AwareDatetime | None = None
    visit_count: int | None = None
    merged_into: UUID | None = None
    updated_at: AwareDatetime | None = None
    thumbnail_version: int | None = None
    stopped_at: AwareDatetime | None = None
    quality: Quality | None = None
    agent_enabled: bool = False
    keep_improving: bool = False
    build_job_id: UUID | None = None
    id: UUID
    created_at: AwareDatetime
    version: int


class SensorCreate(CamelModel):
    name: Name
    kind: Name
    simulated: bool = False


class CalibrationCreate(CamelModel):
    intrinsics: Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)]
    pose: Pose
    quality: FiniteFloat = Field(ge=0, le=1)
    method: Name
    residual_px: FiniteFloat | None = Field(default=None, ge=0)
    registration: Literal["registered", "drift", "lost"] | None = None
    reason: Name | None = None
    resolution: tuple[int, int] | None = None
    inliers: int | None = Field(default=None, ge=0)
    distortion: list[FiniteFloat] | None = None


class CalibrationRead(CalibrationCreate):
    version: int
    created_at: AwareDatetime


class SensorRead(SensorCreate):
    bridge: bool = False
    id: UUID
    calibration: CalibrationRead | None
    # Snapshot roster only: one row per physical device. `deviceId` is an
    # opaque per-place label (never the phone's instance value) and `aliases`
    # are the device's earlier per-scan sensor ids in this place, so trails,
    # keyframes and participants keyed by those ids resolve to this row.
    device_id: str | None = None
    aliases: list[UUID] = Field(default_factory=list)


class TilePart(CamelModel):
    pose: Pose
    size: Annotated[list[Annotated[FiniteFloat, Field(gt=0)]], Field(min_length=3, max_length=3)]
    color: int = Field(ge=0, le=0xFFFFFF)


Material = Literal["wood", "metal", "fabric", "soil", "stone", "glass", "plastic", "other"]


class OrientedBox(CamelModel):
    """Gravity-aligned: rotation is about +Y only. `size` is full extents (x, y, z)."""

    center: Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
    size: Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
    rotation: Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)]


class FlightState(CamelModel):
    sequence: int = Field(ge=0, le=2**31 - 1, strict=True)
    leg: int = Field(ge=0, le=255, strict=True)
    battery_percent: FiniteFloat | None = Field(default=None, ge=0, le=100, strict=True)
    flight: Literal["grounded", "takingOff", "flying", "landing", "unknown"]
    tracking: Literal["searching", "locked", "weak", "lost"]
    captured_ms: int = Field(ge=0, le=2**53 - 1, strict=True)


class DronePathPoint(CamelModel):
    device_ms: int
    body_from_camera: Pose


class DroneObservation(FlightState):
    # Relative to the camera, so a later place realignment carries both poses.
    body_from_camera: Pose | None
    # Where the body was since the picture before, relative to this picture's camera too.
    path: list[DronePathPoint] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Where it goes next, nearest first, relative to this picture's camera as well.
    ahead: list[Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # What the battery leaves for scanning before the way home.
    seconds_left: int | None = Field(default=None, exclude_if=lambda v: v is None)
    intrinsics: list[FiniteFloat] | None
    digest: str


class ElementCreate(CamelModel):
    drone: DroneObservation | None = Field(default=None, exclude_if=lambda v: v is None)
    parts: list[TilePart] | None = Field(default=None, max_length=100)
    id: Name
    class_name: Name = Field(alias="class")
    layer: Name
    pose: Pose
    bounds: Annotated[list[FiniteFloat], Field(min_length=6, max_length=6)]
    # "edited": an agent model object the owner moved or hid (POST .../agent/versions/{n}/edits).
    provenance: Literal["observed", "inferred", "predicted", "unknown", "edited"]
    evidence_refs: list[str]
    # Clocks (v1.7). deviceMs is the sensor's own frame clock, as sent. receivedMs is
    # the server clock (Unix ms) when the evidence first reached a scene service or,
    # if the writer omits it, the API. Neither changes createdAt or effectiveAt.
    device_ms: int | None = Field(default=None, ge=0)
    # Time since the first archived frame, preserved across photo replacements.
    frame_us: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    received_ms: int | None = Field(default=None, ge=0)
    # Which pass wrote it. "capture": rebuilt by the server from the scan's full uploaded
    # capture (Quality Fast, app/worker/photo.py), replacing the live preview's photos.
    # Absent: written live.
    # "live-people": anonymous single-camera observations with limited retention.
    source: Literal["live", "capture", "live-people"] | None = None
    # Textured mesh levels (`layer: real`, `class: mesh-lod`): 0 is the coarse whole
    # scan, higher is finer. `url` is the GLB (the element's preview), in the scan's
    # capture frame; `pose` places it. `triangles` as packed.
    lod: int | None = Field(default=None, ge=0, le=16)
    url: str | None = Field(default=None, max_length=512)
    triangles: int | None = Field(default=None, ge=0)
    # Agent model objects only (`modeling.publish`; `append` refuses them elsewhere). A
    # rigid transform [x, y, z, qx, qy, qz, qw] on top of the built object from the
    # owner's edits, null is identity; parts and mesh bytes stay as built.
    offset: Pose | None = None
    # Hidden by the owner: still in the version, not drawn and not judged.
    hidden: bool = False
    # Hints for the live-camera and robot threads, set by the modeling agent (the class
    # itself is `class`). Unknown is null.
    movable: StrictBool | None = None
    material: Material | None = None
    hinge: Literal["left", "right", "top"] | None = None
    # Computed by the server from the object's geometry with its offset applied, in place
    # metres with +Y up: a gravity-aligned oriented box and the floor footprint.
    box: OrientedBox | None = None
    footprint: list[Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]] | None = None


#: The element fields only agent model objects carry; other rows store none of them.
MODEL_ONLY = frozenset({"offset", "hidden", "movable", "material", "hinge", "box", "footprint"})


class ElementRead(ElementCreate):
    created_at: AwareDatetime
    superseded_at: AwareDatetime | None
    version: int


class EventCreate(CamelModel):
    revises: UUID | None = None
    kind: Name
    sensor_id: UUID | None = None
    element_refs: list[str]
    payload: dict[str, Any]
    time: AwareDatetime


class SceneEventRead(EventCreate):
    id: UUID
    version: int


class RevisionCreate(CamelModel):
    effective_at: AwareDatetime | None = None
    op: Literal["upsert", "remove", "event", "version"]
    element: ElementCreate | None = None
    id: Name | None = None
    event: EventCreate | None = None
    preview_base64: str | None = Field(default=None, min_length=4, max_length=4_194_304)
    expected_version: int | None = Field(default=None, ge=0)


class RevisionRead(CamelModel):
    event_id: UUID | None = None
    effective_at: AwareDatetime
    version: int
    created_at: AwareDatetime
    op: str
    element_id: str | None


class Snapshot(CamelModel):
    drone_scans: bool = Field(default=False, exclude_if=lambda enabled: not enabled)
    scans: list[ScanRead] = Field(default_factory=list)
    scene: SceneRead
    sensors: list[SensorRead]
    elements: list[ElementRead]
    events: list[SceneEventRead]


class HistorySensor(SensorRead):
    """A sensor with everything needed to place it at a past instant."""

    registered_at: AwareDatetime
    retired_at: AwareDatetime | None
    # Oldest first. `calibration` is the newest.
    calibrations: list[CalibrationRead]


class History(CamelModel):
    """A stretch of the timeline in one answer: every instant from `start` to `end`.

    No `start` when it reaches back to the place's first revision.
    """

    start: AwareDatetime | None
    end: AwareDatetime
    sensors: list[HistorySensor]
    elements: list[ElementRead]


class GrantRequest(CamelModel):
    role: Literal["viewer", "sensor", "worker"]
    sensor_id: UUID | None = None
    # A named worker joins as `worker:<name>`: buildup trusts `worker:vision` alone to
    # send estimated geometry for another participant (protocol v1.10).
    worker: Literal["vision"] | None = None


class Suggestion(CamelModel):
    """A weak or ambiguous match. The phone shows it and asks Join or New."""

    scene_id: UUID
    # Base64 JPEG (<= 480 x 320) of the place's cover, as before.
    thumbnail: str
    # Phone-auth GET for the same cover at <= 320 px.
    thumbnail_url: str | None = None
    # Base64 JPEG, the same size as `thumbnail`: the new scan's coloured depth
    # seen from the cover's camera through the proposed fit, black elsewhere.
    # Drawn over the thumbnail at half opacity it lines up when the fit is right.
    overlay: str | None = None
    # Up to 1500 place surface points as flat x, y, z triples in the phone's own
    # scan (ARKit) frame, metres, mapped through the inverse of `pose`.
    points: list[FiniteFloat] = Field(default_factory=list)
    # Proposed scan-to-place transform, translation then xyzw quaternion.
    pose: Pose | None = None
    # 0-1 display score. A heuristic for the prompt, not a probability.
    confidence: FiniteFloat | None = None
    # "ask": wait for Join or New. "join" is reserved for a strong fit the phone
    # may accept after a countdown. This server merges strong fits itself and
    # never sends a suggestion for them, so it sends "ask" only.
    outcome: Literal["ask", "join"] | None = None


class Grant(CamelModel):
    pose: Pose | None = None
    result: str | None = None
    suggestion: Suggestion | None = None
    url: str
    token: str
    scene_id: UUID
    identity: str


class CoarseLocation(CamelModel):
    latitude: FiniteFloat = Field(ge=-90, le=90)
    longitude: FiniteFloat = Field(ge=-180, le=180)
    # Optional. headingDeg is the compass bearing (degrees clockwise from true north) of
    # the ARKit session frame's -Z axis, so a scan with no visual link can still be turned.
    horizontal_accuracy_m: FiniteFloat | None = Field(default=None, gt=0, le=5000)
    heading_deg: FiniteFloat | None = Field(default=None, ge=0, lt=360)
    heading_accuracy_deg: FiniteFloat | None = Field(default=None, gt=0, le=180)


class Keyframe(CamelModel):
    pose: Pose
    patch: str = Field(min_length=32, max_length=400000)


class MatchScan(CamelModel):
    location: CoarseLocation | None = None
    keyframes: list[Keyframe] = Field(default_factory=list, max_length=7)
    choice: UUID | Literal["new"] | None = None
    # The phone loaded `previousScanId`'s saved ARWorldMap. `arSessionId` is the same id
    # when that map was restored; `relocalized` once ARKit found its place in it, at
    # `relocalizedAt` (possibly mid-scan). All optional; see place_graph.relocalized_link.
    ar_session_id: str | None = Field(default=None, min_length=1, max_length=64)
    relocalized: bool | None = None
    relocalized_at: AwareDatetime | None = None
    previous_scan_id: UUID | None = None
    # Distance the phone has walked in this ARKit session, and how often tracking reset.
    walked_m: FiniteFloat | None = Field(default=None, ge=0, le=100000)
    tracking_resets: int | None = Field(default=None, ge=0, le=10000)


class MoveScan(CamelModel):
    scene_id: UUID


class PlaceObservation(CamelModel):
    """Posed RGB-D keyframes already expressed in the place frame."""

    keyframes: list[Keyframe] = Field(min_length=1, max_length=7)


class PhoneScan(MatchScan):
    place_id: UUID | None = None
    provisional: bool = False
    simulated: bool = False
    scan_id: UUID
    name: Name


#: How far a phone's float32 pose may stray from rigid: orthonormal columns, det +1.
RIGID_TOLERANCE = 1e-3


def rigid_pose(values: list[float]) -> list[float]:
    """A column-major 4x4 that is a rotation plus a translation, nothing else."""

    def at(row: int, column: int) -> float:
        return values[4 * column + row]

    tol = RIGID_TOLERANCE
    if any(abs(at(3, c)) > tol for c in range(3)) or abs(at(3, 3) - 1) > tol:
        raise ValueError("camera pose's last row must be 0, 0, 0, 1")
    for a in range(3):
        for b in range(3):
            dot = sum(at(r, a) * at(r, b) for r in range(3))
            if abs(dot - (a == b)) > tol:
                raise ValueError("camera pose's rotation is not orthonormal")
    det = (
        at(0, 0) * (at(1, 1) * at(2, 2) - at(1, 2) * at(2, 1))
        - at(0, 1) * (at(1, 0) * at(2, 2) - at(1, 2) * at(2, 0))
        + at(0, 2) * (at(1, 0) * at(2, 1) - at(1, 1) * at(2, 0))
    )
    if abs(det - 1) > tol:
        raise ValueError("camera pose's rotation is a reflection")
    return values


class ScanEvent(CamelModel):
    """POST /scenes/{sceneId}/scans/{scanId}/events: a phone-side event of its own scan."""

    type: Literal["relocalized"]
    relocalized_at: AwareDatetime
    # Column-major 4x4 camera pose in the scan's ARKit frame; rigid (`rigid_pose`).
    camera_pose: Annotated[
        list[FiniteFloat], Field(min_length=16, max_length=16), AfterValidator(rigid_pose)
    ]


class ScanEventAccepted(CamelModel):
    id: UUID


class Deletion(CamelModel):
    id: UUID
    deleted_at: AwareDatetime | None


class HistoryQuery(CamelModel):
    """POST /places/phone/history. IDs the phone still holds locally."""

    scan_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    capture_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    cursor: str | None = Field(default=None, max_length=512)


class HistoryRow(CamelModel):
    """One visit. At least one of scanId and captureId is present."""

    scan_id: UUID | None = None
    capture_id: UUID | None = None
    place_id: UUID | None = None
    name: str | None = None
    started_at: AwareDatetime
    simulated: bool | None = None


class HistoryPage(CamelModel):
    scans: list[HistoryRow]
    next_cursor: str | None


class StoredQuery(CamelModel):
    """POST /places/phone/stored. Uploaded scans whose raw files the phone wants to free."""

    capture_ids: list[UUID] = Field(max_length=25)


class StoredCapture(CamelModel):
    """The server holds every byte of this scan. `bytes` is its archive's size."""

    capture_id: UUID
    bytes: int


class StoredCaptures(CamelModel):
    captures: list[StoredCapture]


class BundleMember(CamelModel):
    path: str = Field(min_length=1, max_length=1024)
    bytes: int = Field(ge=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class BundleDiffQuery(CamelModel):
    """POST /captures/bundles/{bundleId}/diff. The archive's member inventory."""

    scan_id: UUID
    files: list[BundleMember] = Field(default_factory=list, max_length=100_000)


class LiveKeyframe(CamelModel):
    id: str
    # Sensor-clock frame ms from the id, null for start views (kf:<sensor>:start<i>).
    ms: int | None
    version: int


class LiveChunk(CamelModel):
    id: str
    anchor: int
    version: int


class LiveReceived(CamelModel):
    """What the scene services stored from this scan's live stream."""

    keyframes: list[LiveKeyframe] = Field(default_factory=list)
    mesh_chunks: list[LiveChunk] = Field(default_factory=list)
    # Depth is stored inside keyframes (T2KF), so these are the keyframe ms.
    depth_frames: list[int] = Field(default_factory=list)


class BundleDiff(CamelModel):
    video_pieces: bool = True
    # Archive members the server already holds byte for byte at that size.
    have: list[BundleMember]
    live: LiveReceived


class SegmentMember(CamelModel):
    # A flat archive member name, the same safe names the bundle writer uses.
    path: str = Field(min_length=1, max_length=99, pattern=r"^[A-Za-z0-9._-]+$")
    bytes: int = Field(ge=1)


class SegmentCreate(CamelModel):
    """PUT /captures/bundles/{bundleId}/segments/{segmentId}. Whole finished members,
    sent while the scan is recording, as one USTAR: each member's 512-byte header and
    padded bytes in order, then two zero blocks. `bytes` is that archive's size."""

    members: list[SegmentMember] = Field(min_length=1, max_length=512)
    bytes: int = Field(ge=1)


class SegmentRead(CamelModel):
    video_pieces: bool = True
    id: UUID
    bundle_id: UUID
    bytes: int
    status: str
    members: list[SegmentMember]


class SegmentUpload(CamelModel):
    segment: SegmentRead
    # One presigned part: a segment is never larger than one part.
    upload: UploadWindow | None


class LodLevel(CamelModel):
    level: int
    triangles: int
    # Relative to the scene base: GET /scenes/{id}{path}.
    path: str


class LodManifest(CamelModel):
    """GET /scenes/{id}/lod. Coarse first, then finer."""

    version: int
    mesh: list[LodLevel]
    # Longest edge that /previews/{version}?max= honours for keyframes.
    photo_max: int | None = None


class PairingCreate(CamelModel):
    """A new phone place for the laptop's pairing view."""

    name: Name


class PairingRead(CamelModel):
    """Returned once to the operator. `code` is shown as text, `link` as a QR code."""

    place_id: UUID
    name: str
    code: str
    link: str
    expires_at: AwareDatetime
    # `link` drawn as an inline SVG QR code, as the capture handoff does.
    qr_svg: str


class PairingRedeem(CamelModel):
    code: Annotated[str, Field(min_length=1, max_length=32)]


class PairedPlace(CamelModel):
    """What a phone learns from a code: the place to name as `placeId` on admission."""

    place_id: UUID
    name: str


ProgressStep = Literal[
    "preparing", "uploading", "aligning", "meshing", "texturing", "ready", "failed"
]
FailedStep = Literal["uploading", "aligning", "meshing", "texturing"]
BuildStage = Literal["aligning", "first", "final"]


class StepProgress(CamelModel):
    confirmed_bytes: int | None = Field(default=None, ge=0, le=2**63 - 1)
    bytes_per_second: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    total_bytes: int | None = None
    step: ProgressStep
    # 0-1 within the step, or null when unknown.
    fraction: float | None = Field(default=None, ge=0, le=1)
    failed_step: FailedStep | None = None
    # Short words for a failure ("Upload failed", "Alignment failed", ...).
    error: str | None = None
    updated_at: AwareDatetime
    # A build's own stages, in order, and the one running. `step` stays for older phones.
    stages: list[BuildStage] | None = None
    stage: BuildStage | None = None
    # 0-1 within `stage`, and the seconds it has left; null when no past build tells.
    stage_fraction: float | None = Field(default=None, ge=0, le=1)
    remaining_s: int | None = Field(default=None, ge=0)
    # waiting: no worker has it yet. slow: over twice its forecast. restarting: its
    # worker went away and another takes over.
    pace: Literal["waiting", "running", "slow", "restarting"] | None = None


class ScanProgress(StepProgress):
    """One step bar: Uploading 42% -> Aligning photos -> Building mesh -> Texturing -> Ready."""

    # The running (or last) Make it better job, in the same shape.
    improve: StepProgress | None = None


class UploadProgress(CamelModel):
    confirmed_bytes: int | None = Field(default=None, ge=0, le=2**63 - 1)
    bytes_per_second: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    fraction: float = Field(ge=0, le=1)


ImproveId = Literal["detail", "texture", "area"]


class ImproveOption(CamelModel):
    id: ImproveId
    label: str
    # Estimated cost range in US dollars, [low, high].
    usd: tuple[float, float]
    minutes: int
    needs_focus: bool = False


class ImproveOptions(CamelModel):
    options: list[ImproveOption]


class Focus(CamelModel):
    # Metres, in the scene (place) frame, or with frame "scan" in the scan's own ARKit
    # frame (the server applies the scan's pose).
    center: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    radius_m: FiniteFloat = Field(gt=0, le=50)
    frame: Literal["scene", "scan"] = "scene"


class ImproveRequest(CamelModel):
    option: ImproveId
    focus: Focus | None = None


class ImproveAccepted(CamelModel):
    job_id: UUID
    option: ImproveId
    usd: tuple[float, float]


class ActivitySpan(CamelModel):
    start: AwareDatetime
    end: AwareDatetime


class SensorActivity(CamelModel):
    """When one camera was on. A phone's times are its scans."""

    id: UUID
    spans: list[ActivitySpan]


class Activity(CamelModel):
    spans: list[ActivitySpan]
    last_change_at: AwareDatetime | None
    sensors: list[SensorActivity]


AlertText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class AlertCreate(CamelModel):
    text: AlertText
    notify: StrictBool = True


class AlertUpdate(CamelModel):
    text: AlertText | None = None
    notify: StrictBool | None = None


class AlertRead(CamelModel):
    id: UUID
    text: str
    notify: bool
    created_at: AwareDatetime


class Alerts(CamelModel):
    """`available`: this place's cameras are checked at all (LIVE_ALERTS)."""

    available: bool
    #: Set while a daily limit is used up: no camera is checked before this time.
    paused_until: AwareDatetime | None = None
    alerts: list[AlertRead]


class AlertFrame(CamelModel):
    at: AwareDatetime
    # A still no wider than 768 px. The JPEG is about 60 KB.
    jpeg_base64: str = Field(min_length=4, max_length=400_000)


class AlertCheck(CamelModel):
    """One change of a camera's view: stills in order, the first from just before it."""

    sensor_id: UUID
    frames: list[AlertFrame] = Field(min_length=2, max_length=8)


class AlertHit(CamelModel):
    event: EventCreate
    revision: RevisionRead


class PlacementStep(CamelModel):
    gate: Literal[
        "scan",
        "texture",
        "photo",
        "coarse",
        "refineCount",
        "refineLens",
        "refined",
        "count",
        "ratio",
        "coverage",
        "spread",
        "behind",
        "score",
        "rms",
        "centre",
        "winner",
        "patchCount",
        "patch",
        "bundleLens",
        "bundleSingular",
        "bundleSpread",
        "stability",
        "agreement",
        "nightCount",
        "nightLens",
        "nightResidual",
        "final",
        "drift",
        "stale",
    ]
    values: Annotated[
        dict[
            Literal[
                "photos",
                "usable",
                "features",
                "view",
                "matches",
                "inliers",
                "fx",
                "fy",
                "cx",
                "cy",
                "k1",
                "k2",
                "ratio",
                "minimum",
                "coveragePct",
                "spreadM2",
                "rms",
                "radius",
                "success",
                "clipped",
                "behind",
                "groups",
                "cm",
                "deg",
                "iteration",
                "fraction",
                "median",
                "zoom",
                "shift",
                "sigmaM",
                "reported",
                "anchored",
                "score",
                "best",
                "version",
                "timeMs",
            ],
            Annotated[float, Field(strict=True, allow_inf_nan=False)],
        ],
        Field(max_length=16),
    ]


class PlacementAttempt(CamelModel):
    frames: Annotated[int, Field(strict=True, ge=1, le=30)]
    decision: Literal[
        "registered", "scan", "texture", "matches", "geometry", "patch", "night", "error"
    ]
    steps: Annotated[list[PlacementStep], Field(min_length=1, max_length=128)]
