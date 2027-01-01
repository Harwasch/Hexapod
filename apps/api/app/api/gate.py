"""Who is asking, and may they reach this route and these ids? Runs before every route.

Deny by default, in three layers:

1. **Signed out.** With a write token configured (always, in production) a request with
   no credential reaches only PUBLIC routes: health, the open landing-page forms and
   browser pairing. Every scan, place, job, site and model read needs a credential.
2. **Customers.** A signed-in customer (a Neon Auth JWT) reaches only CUSTOMER routes,
   and on those only ids their account owns. Anything not listed answers 403, so a new
   route is closed to customers until someone adds it here and owner-checks it.
3. **Everyone else** (the operator token, phone key, paired browsers, the modeling
   worker): today's credentials, all the founder's. Their routes keep their own checks,
   and the ids in the path must belong to the founder, or to a customer who said yes
   (a live SupportGrant), in which case the access is logged.

A place key (`wo_pk_...`) reaches only its own place and the routes its scopes list.

Ownership is checked here from the path's ids, once, the same way for every route, so a
route cannot forget it. A mismatch answers 404, never 403: a stranger learns nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
import uuid
from collections.abc import Callable, Generator, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Annotated, Literal

from fastapi import Depends, Request
from fastapi.security.utils import get_authorization_scheme_param
from sqlalchemy import func, literal, select, update
from sqlalchemy.orm import Session
from starlette.routing import compile_path

from app.api.deps import SettingsDep, _db, check_phone_key
from app.config import Settings
from app.models import Asset, Capture, Job, Site
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    AccessLog,
    Account,
    Membership,
    Person,
    PlaceShare,
    ShareSession,
    SupportGrant,
)
from app.models.base import utcnow
from app.models.scene import PhonePlace, PlacePairing, Scene, SceneScan
from app.services import (
    audit,
    browser_pairing,
    consents,
    customer_auth,
    entitlements,
    handoff,
    identity,
    organizations,
    phone_key,
    place_keys,
    place_pairing,
    recent_signin,
    staff,
    usage,
)
from app.services.errors import (
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
)
from app.services.phone_device import device_hash
from app.services.ratelimit import client_key, limits_of

Kind = Literal[
    "anonymous", "customer", "operator", "agent", "browser", "device", "place-key", "service"
]


@dataclass
class Caller:
    kind: Kind
    #: The account whose rows this caller may reach. None: signed out.
    owner_id: uuid.UUID | None
    #: Set once the gate has matched a CUSTOMER route and checked every id on it.
    customer_route: bool = False
    place_key: place_keys.PlaceGrant | None = None
    #: A machine with its own narrow key (SERVICE_SCOPES), instead of the operator token.
    service: str | None = None
    #: A phone that isn't signed in, reading a place made on it or paired with it (PHONE_PLACE_READS).
    phone_place: bool = False
    #: Places opened under a customer's SupportGrant, for the access log.
    granted: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    #: A customer who has not yet confirmed their age reaches only _BEFORE_AGE.
    age_confirmed: bool = True
    person_id: uuid.UUID | None = None
    email: str | None = None
    role: str = ""
    suspended: bool = False
    activity_log: bool = True
    read_only: bool = False
    allow_suspended: bool = False
    shared_place: uuid.UUID | None = None
    signin_session: str | None = None
    signin_method: str = ""
    missing_policy: str | None = None
    auth_time: int | None = None
    receipt: recent_signin.Receipt | None = field(default=None, repr=False)
    subject: str = field(default="", repr=False)

    @property
    def founder(self) -> bool:
        return self.owner_id == FOUNDER_ACCOUNT_ID and self.kind not in ("customer", "anonymous")


def _compile(routes: Iterable[tuple[str, str]]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((method, compile_path(path)[0]) for method, path in routes)


def _matches(table: tuple[tuple[str, re.Pattern[str]], ...], method: str, path: str) -> bool:
    return any(m == method and pattern.fullmatch(path) for m, pattern in table)


V1 = "/api/v1"
#: Open to a signed-out visitor. Each carries its own rate limit and body cap (main.py).
PUBLIC = _compile(
    [
        ("GET", "/healthz"),
        ("GET", V1 + "/health"),
        ("GET", V1 + "/health/live"),
        ("GET", V1 + "/openapi.json"),
        ("GET", V1 + "/docs"),
        ("POST", V1 + "/tapo/device"),
        ("POST", V1 + "/places/pairing/browser"),
        ("POST", V1 + "/places/pairing/browser/poll"),
        ("POST", V1 + "/public/parcels/near"),
        ("POST", V1 + "/scan-requests"),
        # The private link's token, in the body, is what opens these.
        ("POST", V1 + "/scan-requests/video"),
        ("POST", V1 + "/scan-requests/video/finish"),
        ("POST", V1 + "/scan-requests/video/status"),
        ("POST", V1 + "/reports"),
        ("POST", V1 + "/guest-scans"),
    ]
)

#: SCAN_LOCKDOWN=compat only: what iPhone builds up to 71 read without sending their key.
#: Each needs the exact random id, which no signed-out list gives away any more.
COMPAT_READS = _compile(
    [
        ("GET", V1 + "/captures/{capture_id:uuid}"),
        ("GET", V1 + "/captures/{capture_id:uuid}/model.glb"),
        ("GET", V1 + "/captures/{capture_id:uuid}/splat.ply"),
        ("GET", V1 + "/sites/{site_id:uuid}"),
    ]
)
#: Reads whose handlers check no credential, opened here to a phone key this gate verifies.
PHONE_READS = _compile(
    [
        ("GET", V1 + "/sites"),
        ("GET", V1 + "/sites/{site_id:uuid}"),
        ("GET", V1 + "/captures/{capture_id:uuid}/model.glb"),
        ("GET", V1 + "/captures/{capture_id:uuid}/splat.ply"),
        # The phone web page (apps/web/src/upload) follows its runs with these.
        ("GET", V1 + "/recipes"),
        ("GET", V1 + "/captures"),
        ("GET", V1 + "/captures/{capture_id:uuid}/live"),
        ("GET", V1 + "/captures/{capture_id:uuid}/live/{rest:path}"),
        ("GET", V1 + "/jobs"),
        ("GET", V1 + "/jobs/{job_id:uuid}"),
        ("GET", V1 + "/jobs/{job_id:uuid}/steps/{step_id:uuid}/log"),
    ]
)
#: LAND_AUTH_MODE=oidc only (never with production's "pilot"): the workspace routes, whose
#: tokens this gate verifies like their own dependency does (workspace_deps).
_WORKSPACE = re.compile(V1 + r"/(land|research|workspaces|invitations)(/|$)")

_SCENE = V1 + "/scenes/{scene_id}"
_PLACE = V1 + "/places/{scene_id}"
_SCAN = _SCENE + "/scans/{scan_id}"
#: What the phone app draws a place from: its finished model, photos and timeline. Every copy
#: of the app carries the same phone key, so the key opens these only for an installation the
#: place was made on or paired with (browser_pairing.places); joining a place by its id is not
#: enough. A person signed in on the phone has CUSTOMER_ROUTES instead.
PHONE_PLACE_READS = _compile(
    [
        ("GET", _SCENE + "/snapshot"),
        ("GET", _SCENE + "/previews/{version}"),
        ("GET", _SCENE + "/activity"),
    ]
)
#: What a signed-in customer may do. Every id in these paths is owner-checked below,
#: and list routes filter by owner (scenes.scenes, scenes.active_scenes).
# A support grant or the live service's broad scene scope cannot install,
# inspect or revoke someone's bridge. Preview precedes choosing the place.
_BRIDGE_MANAGEMENT = [
    ("POST", V1 + "/tapo/preview"),
    ("GET", _SCENE + "/tapo"),
    ("POST", _SCENE + "/tapo"),
    ("DELETE", _SCENE + "/tapo"),
    ("POST", _SCENE + "/tapo/device"),
]
_ATTEMPTS = ("GET", _SCENE + "/sensors/{sensor_id}/placement-attempts")
_CALIBRATE = ("PUT", _SCENE + "/sensors/{sensor_id}/calibration")
_RUNS = _SCENE + "/agent/runs"
_RUN = _RUNS + "/{run_id}"
_RUN_OWNER = [
    ("GET", _SCENE + "/agent/options"),
    ("GET", _RUNS),
    ("POST", _RUNS),
    ("GET", _RUN),
    ("DELETE", _RUN),
    ("POST", _RUN + "/terminal"),
]
_DRAW = _SCENE + "/draw"
_DRAW_JOB = _DRAW + "/jobs/{draw_id}"
_DRAW_OWNER = [
    ("GET", _DRAW + "/status"),
    ("POST", _DRAW),
    ("GET", _DRAW + "/jobs"),
    ("GET", _DRAW_JOB),
    ("PUT", _DRAW_JOB + "/score"),
    ("POST", _DRAW_JOB + "/cancel"),
    ("GET", _DRAW_JOB + "/picture"),
    ("GET", _DRAW_JOB + "/real-photo"),
]
_OWNER_ONLY = _compile([*_BRIDGE_MANAGEMENT, *_RUN_OWNER, _ATTEMPTS, *_DRAW_OWNER])
_PLACEMENT = _compile([_CALIBRATE])

_LEGACY_CUSTOMER_ROUTES = [
    _ATTEMPTS,
    *_DRAW_OWNER,
    *_RUN_OWNER,
    *_BRIDGE_MANAGEMENT,
    _CALIBRATE,
    ("GET", V1 + "/me"),
    ("DELETE", V1 + "/me"),
    ("POST", V1 + "/me/age"),
    ("POST", V1 + "/me/founder"),
    ("POST", V1 + "/guest-scans/claim"),
    ("GET", V1 + "/scenes"),
    ("GET", V1 + "/scenes/active"),
    ("GET", V1 + "/scenes/starts"),
    ("POST", V1 + "/live/wake"),
    ("GET", _SCENE),
    ("PATCH", _SCENE),
    ("DELETE", _SCENE),
    ("POST", _SCENE + "/restore"),
    ("GET", _SCENE + "/snapshot"),
    ("GET", _SCENE + "/lod"),
    ("GET", _SCENE + "/lod/mesh/{level}"),
    ("GET", _SCENE + "/library"),
    ("GET", _SCENE + "/library/{kind}/{version}/{key}"),
    ("GET", _SCENE + "/previews/{version}"),
    ("GET", _SCENE + "/thumbnail/{version}"),
    ("GET", _SCENE + "/versions"),
    ("GET", _SCENE + "/events"),
    ("GET", _SCENE + "/elements"),
    ("GET", _SCENE + "/activity"),
    ("GET", _SCENE + "/alerts"),
    ("POST", _SCENE + "/alerts"),
    ("PATCH", _SCENE + "/alerts/{alert_id}"),
    ("DELETE", _SCENE + "/alerts/{alert_id}"),
    ("GET", _SCENE + "/history"),
    ("GET", _SCENE + "/chunks"),
    ("GET", _SCENE + "/sensors"),
    ("GET", _SCENE + "/sensors/{sensor_id}"),
    ("GET", _SCENE + "/sensors/{sensor_id}/calibration"),
    ("POST", _SCENE + "/token"),  # viewer role only (scenes.room_grant)
    ("POST", _SCENE + "/build"),
    ("GET", _SCAN + "/progress"),
    ("GET", _SCAN + "/improve-options"),
    ("POST", _SCAN + "/improve"),
    ("DELETE", _SCENE + "/scans/{scan_id}"),
    ("POST", _SCENE + "/scans/{scan_id}/restore"),
    # "New place" and its phone code. A code names no place in the path, so redeeming one
    # checks the owner itself (places.redeem_pairing).
    ("POST", V1 + "/places/pairing"),
    ("POST", V1 + "/places/pairing/redeem"),
    ("POST", _PLACE + "/pairing"),
    ("POST", _PLACE + "/observations"),
    ("GET", _PLACE + "/scenes"),
    ("POST", _PLACE + "/scenes/{group}/pose"),
    ("POST", _PLACE + "/placements/{batch}/undo"),
    ("GET", _PLACE + "/lod"),
    ("PATCH", _PLACE),
    ("DELETE", _PLACE),
    ("POST", _PLACE + "/restore"),
    ("DELETE", _PLACE + "/scans/{scan_id}"),
    ("POST", _PLACE + "/scans/{scan_id}/restore"),
    ("GET", _PLACE + "/keys"),
    ("POST", _PLACE + "/keys"),
    ("DELETE", _PLACE + "/keys/{key_id}"),
    # 404 unless BROWSER_CAMERA lets this account (browser_camera.camera_caller).
    ("GET", _PLACE + "/browser-camera"),
    ("POST", _PLACE + "/browser-camera"),
    ("POST", _PLACE + "/browser-camera/link"),
    ("POST", _PLACE + "/browser-camera/{sensor_id}/recordings"),
    ("GET", _PLACE + "/support"),
    ("POST", _PLACE + "/support"),
    ("DELETE", _PLACE + "/support/{grant_id}"),
    # The Simulator's agent panel. Not /agent/tasks: that queue is the home runner's,
    # which never works on a customer's place.
    ("GET", _SCENE + "/agent"),
    ("GET", _SCENE + "/agent/enabled"),
    ("PUT", _SCENE + "/agent/enabled"),
    ("GET", _SCENE + "/agent/versions/{version}"),
    ("GET", _SCENE + "/agent/versions/{version}/compare"),
    ("GET", _SCENE + "/agent/versions/{version}/elements/{key}/mesh"),
    ("POST", _SCENE + "/agent/versions/{version}/edits"),
    ("POST", _SCENE + "/agent/versions/{version}/restore"),
    ("POST", _SCENE + "/agent/rollback/{version}"),
    ("GET", _SCENE + "/sim/manifest"),
    # Scanning with the phone app, signed in: the app sends the sign-in where it sent the
    # shared phone key. New rows take the caller's account (creator below).
    ("GET", V1 + "/sites"),
    ("GET", V1 + "/sites/{site_id}"),
    ("GET", V1 + "/captures/{capture_id}"),
    ("GET", V1 + "/captures/{capture_id}/model.glb"),
    ("GET", V1 + "/captures/{capture_id}/splat.ply"),
    ("PUT", V1 + "/captures/{capture_id}/bundle-upload"),
    ("POST", V1 + "/captures/{capture_id}/process-bundle"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/abort"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/complete"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/parts"),
    ("POST", V1 + "/captures/{capture_id}/upload-progress"),
    ("PUT", V1 + "/captures/bundles/{bundle_id}"),
    ("POST", V1 + "/captures/bundles/{bundle_id}/diff"),
    ("PUT", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}"),
    ("POST", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}/complete"),
    ("POST", V1 + "/places/phone"),
    ("POST", V1 + "/places/phone/history"),
    ("POST", V1 + "/places/phone/stored"),
    ("POST", V1 + "/places/phone/{scan_id}/match"),
    ("POST", V1 + "/places/phone/{scan_id}/stop"),
    ("GET", V1 + "/places/phone/{scan_id}/suggestion/thumbnail"),
    ("POST", V1 + "/scenes/phone"),
    ("POST", V1 + "/scenes/phone/{scan_id}/match"),
    ("POST", V1 + "/scenes/phone/{scan_id}/stop"),
    ("POST", _SCAN + "/events"),
    ("POST", _SCAN + "/upload-progress"),
]
#: Where a phone key, handoff token, Tapo code or browser session is worth presenting: the
#: handlers of exactly these routes verify it. On any other route an unrecognised bearer is
#: nobody (tests/test_scan_lockdown.py holds both lists equal to the published contract).
DEVICE_ROUTES = [
    ("POST", V1 + "/ask"),
    ("PUT", V1 + "/captures/bundles/{bundle_id}"),
    ("POST", V1 + "/captures/bundles/{bundle_id}/diff"),
    ("PUT", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}"),
    ("POST", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}/complete"),
    ("GET", V1 + "/captures/{capture_id}"),
    ("PUT", V1 + "/captures/{capture_id}/bundle-upload"),
    ("POST", V1 + "/captures/{capture_id}/files"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/abort"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/complete"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/parts"),
    ("POST", V1 + "/captures/{capture_id}/upload-progress"),
    ("POST", V1 + "/captures/{capture_id}/process-bundle"),
    ("POST", V1 + "/live/wake"),
    ("POST", V1 + "/phone/captures"),
    ("POST", V1 + "/phone/captures/{capture_id}/process"),
    ("POST", V1 + "/phone/captures/{capture_id}/refine"),
    ("POST", V1 + "/phone/captures/{capture_id}/stop"),
    ("POST", V1 + "/phone/check"),
    ("GET", V1 + "/places/pairing/browser"),
    ("POST", V1 + "/places/pairing/browser/approve"),
    ("POST", V1 + "/places/pairing/browser/details"),
    ("DELETE", V1 + "/places/pairing/browser/{session_id}"),
    ("POST", V1 + "/places/pairing/redeem"),
    ("POST", V1 + "/places/phone"),
    ("POST", V1 + "/places/phone/history"),
    ("POST", V1 + "/places/phone/stored"),
    ("POST", V1 + "/places/phone/{scan_id}/match"),
    ("POST", V1 + "/places/phone/{scan_id}/stop"),
    ("GET", V1 + "/places/phone/{scan_id}/suggestion/thumbnail"),
    ("GET", V1 + "/properties/{site_id}/entities"),
    ("POST", V1 + "/properties/{site_id}/entities/search"),
    ("POST", V1 + "/scenes/phone"),
    ("POST", V1 + "/scenes/phone/{scan_id}/match"),
    ("POST", V1 + "/scenes/phone/{scan_id}/stop"),
    ("POST", _SCENE + "/build"),
    ("POST", _SCAN + "/events"),
    ("POST", _SCAN + "/improve"),
    ("GET", _SCAN + "/improve-options"),
    ("GET", _SCAN + "/progress"),
    ("POST", _SCAN + "/upload-progress"),
    ("POST", V1 + "/tapo/poll"),
    ("GET", V1 + "/tapo/status"),
    ("POST", V1 + "/tapo/exchange"),
    ("POST", V1 + "/tapo/lease"),
    ("POST", V1 + "/tapo/publish"),
]
BROWSER_ROUTES = [
    ("POST", V1 + "/live/wake"),
    ("PATCH", _PLACE),
    ("GET", _PLACE + "/lod"),
    ("GET", _PLACE + "/scenes"),
    ("GET", V1 + "/scenes"),
    ("GET", V1 + "/scenes/active"),
    ("GET", V1 + "/scenes/starts"),
    ("GET", _SCENE),
    ("PATCH", _SCENE),
    ("GET", _SCENE + "/activity"),
    ("GET", _SCENE + "/alerts"),
    ("POST", _SCENE + "/alerts"),
    ("PATCH", _SCENE + "/alerts/{alert_id}"),
    ("DELETE", _SCENE + "/alerts/{alert_id}"),
    ("GET", _SCENE + "/history"),
    ("GET", _SCENE + "/chunks"),
    ("POST", _SCENE + "/build"),
    ("GET", _SCENE + "/elements"),
    ("GET", _SCENE + "/events"),
    ("GET", _SCENE + "/library"),
    ("GET", _SCENE + "/library/{kind}/{version}/{key}"),
    ("GET", _SCENE + "/lod"),
    ("GET", _SCENE + "/lod/mesh/{level}"),
    ("GET", _SCENE + "/previews/{version}"),
    ("POST", _SCAN + "/events"),
    ("POST", _SCAN + "/improve"),
    ("GET", _SCAN + "/improve-options"),
    ("GET", _SCAN + "/progress"),
    ("POST", _SCAN + "/upload-progress"),
    ("GET", _SCENE + "/sensors"),
    ("GET", _SCENE + "/sensors/{sensor_id}"),
    ("GET", _SCENE + "/sensors/{sensor_id}/calibration"),
    ("GET", _SCENE + "/sim/manifest"),
    ("GET", _SCENE + "/snapshot"),
    ("GET", _SCENE + "/thumbnail/{version}"),
    ("POST", _SCENE + "/token"),
    ("GET", _SCENE + "/versions"),
]
_VERIFIED_BY_ROUTE = {"device": _compile(DEVICE_ROUTES), "browser": _compile(BROWSER_ROUTES)}
_CUSTOMER = _compile(
    [(m, p) for m, p in _LEGACY_CUSTOMER_ROUTES]
    # The same routes spelled with {place_id}, as some handlers name the slot.
    + [(m, p.replace("{scene_id}", "{place_id}")) for m, p in _LEGACY_CUSTOMER_ROUTES]
)
#: What a customer starts that costs money, counted against their daily caps (services/usage.py).
#: Counted once the route is allowed and its ids checked, whatever the handler answers.
#: New scans are counted where they are made (places.start_phone), so a retry is free.
_COSTLY: dict[usage.Kind, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "build": _compile(
        [
            ("POST", _SCENE + "/build"),
            ("POST", _SCAN + "/improve"),
            ("POST", V1 + "/captures/{capture_id}/process-bundle"),
        ]
    ),
}
#: All a customer reaches before the sign-up age check: who am I, say my age, or leave.
_BEFORE_AGE = _compile(
    [
        ("GET", V1 + "/me"),
        ("DELETE", V1 + "/me"),
        ("POST", V1 + "/me/age"),
        ("POST", V1 + "/me/founder"),
    ]
)

#: What each machine key may do (settings.api_service_keys). The live room and scene
#: services build every customer's live scan, so they cross owners, but only on place
#: routes: never uploads, jobs, sites, land, accounts or deleting a place.
_LIVE = [
    ("GET", V1 + "/scenes"),
    ("GET", V1 + "/scenes/active"),
    ("POST", V1 + "/live/gpu"),
    ("POST", V1 + "/live/wake"),
    *(
        (method, _SCENE + tail)
        for method in ("GET", "POST", "PUT", "PATCH")
        for tail in ("", "/{rest:path}")
    ),
    ("DELETE", _SCENE + "/{rest:path}"),
]
_RUNNER = [
    ("POST", _RUN + "/claim"),
    ("POST", _RUN + "/charges"),
    ("PATCH", _RUN + "/charges/{charge_id}"),
    ("POST", _RUN + "/state"),
]
SERVICE_SCOPES = {"live": _compile(_LIVE), "agent-runner": _compile(_RUNNER)}

#: Path slots that name a row with an owner, and how to find it.
_UUID_SLOTS = ("scene_id", "place_id", "scan_id", "capture_id", "site_id", "job_id", "asset_id")
_SLOTS = (*_UUID_SLOTS, "slug", "bundle_id")


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        return None


def owners_of(db: Session, params: dict[str, object]) -> list[tuple[str, uuid.UUID, uuid.UUID]]:
    """(slot, id, owner) for every owned row the path names. Unknown ids are left out:
    the route itself answers 404 for those."""
    found: list[tuple[str, uuid.UUID, uuid.UUID]] = []
    scene_ids: set[uuid.UUID] = set()
    if "slug" in params:
        site = db.execute(
            select(Site.id, Site.owner_id).where(Site.slug == str(params["slug"]))
        ).first()
        if site is not None:
            found.append(("site_id", site.id, site.owner_id))
    if bundle := _uuid(params.get("bundle_id")):
        # A bundle's id is its scan's, and its capture is named after it.
        scanned = db.scalar(
            select(Scene.owner_id)
            .join(SceneScan, SceneScan.scene_id == Scene.id)
            .where(SceneScan.id == bundle)
        )
        stored = db.scalar(select(Capture.owner_id).where(Capture.slug == f"hex-{bundle}"))
        found.extend(("bundle_id", bundle, who) for who in (scanned, stored) if who is not None)
    for slot in _UUID_SLOTS:
        value = _uuid(params.get(slot)) if slot in params else None
        if value is None:
            continue
        if slot in ("scene_id", "place_id"):
            owner = db.scalar(select(Scene.owner_id).where(Scene.id == value))
            scene_ids.add(value)
        elif slot == "scan_id":
            row = db.execute(
                select(Scene.owner_id, Scene.id)
                .join(SceneScan, SceneScan.scene_id == Scene.id)
                .where(SceneScan.id == value)
            ).first()
            owner = row.owner_id if row else None
            if row is not None and scene_ids and row.id not in scene_ids:
                # A scan of another place, under this place's path.
                raise NotFoundError("scan", value)
        elif slot == "capture_id":
            owner = db.scalar(select(Capture.owner_id).where(Capture.id == value))
        elif slot == "site_id":
            owner = db.scalar(select(Site.owner_id).where(Site.id == value))
        elif slot == "asset_id":  # its site's owner; an asset with no site is shared scenery
            owner = db.scalar(
                select(Site.owner_id).join(Asset, Asset.site_id == Site.id).where(Asset.id == value)
            )
        else:  # job_id: a job belongs to its capture's owner
            owner = db.scalar(
                select(Capture.owner_id)
                .join(Job, Job.capture_id == Capture.id)
                .where(Job.id == value)
            )
        if owner is not None:
            found.append((slot, value, owner))
    return found


def _place_of(db: Session, slot: str, value: uuid.UUID) -> uuid.UUID | None:
    if slot in ("scene_id", "place_id"):
        return value
    if slot == "scan_id":
        return db.scalar(select(SceneScan.scene_id).where(SceneScan.id == value))
    return None


def _grant(db: Session, scene_id: uuid.UUID, owner: uuid.UUID) -> uuid.UUID | None:
    now = utcnow()
    return db.scalar(
        select(SupportGrant.id).where(
            SupportGrant.scene_id == scene_id,
            SupportGrant.owner_id == owner,
            SupportGrant.revoked_at.is_(None),
            SupportGrant.expires_at > now,
        )
    )


class LazyDb:
    """A database session opened only when the gate needs one: liveness checks and
    signed-out public routes never touch the database (tests/test_health_live.py)."""

    def __init__(self, request: Request) -> None:
        self._request = request
        self._source: Generator[Session] | None = None
        self._session: Session | None = None

    def __call__(self) -> Session:
        if self._session is None:
            factory = self._request.app.dependency_overrides.get(_db, _db)
            made = factory()
            if isinstance(made, Session):
                self._session = made
            else:
                self._source = made
                self._session = next(made)
        return self._session

    def close(self) -> None:
        source, self._source, self._session = self._source, None, None
        if source is not None:
            source.close()


async def phone_target(request: Request) -> None:
    # FastAPI has already parsed these JSON bodies. Keep database work in the sync gate.
    if (
        request.app.state.settings.organizations
        and "x-organization" not in request.headers
        and request.method == "POST"
        and request.url.path.removeprefix("/api")
        in {"/v1/places/phone", "/v1/scenes/phone", "/v1/places/pairing/redeem"}
        and "json" in request.headers.get("content-type", "application/json").lower()
        and await request.body()
    ):
        body = await request.json()
        if isinstance(body, dict):
            request.state.phone_target = body


def lazy_db(request: Request, _: Annotated[None, Depends(phone_target)]) -> Iterator[LazyDb]:
    session = LazyDb(request)
    try:
        yield session
    finally:
        session.close()


def object_owner(request: Request, db: Session) -> uuid.UUID | None:
    """An existing object can select its membership. The handler still checks its IDs."""
    params = dict(request.path_params)
    body = getattr(request.state, "phone_target", {})
    if request.url.path.endswith("/places/pairing/redeem"):
        code = body.get("code")
        if isinstance(code, str) and len(code) <= 32:
            return db.scalar(
                select(Scene.owner_id)
                .join(PlacePairing, PlacePairing.scene_id == Scene.id)
                .where(
                    PlacePairing.kind == "phone",
                    PlacePairing.redeemed_at.is_(None),
                    PlacePairing.expires_at > utcnow(),
                    PlacePairing.code_hash == place_pairing.digest(code),
                )
            )
    elif body:
        params = {
            "place_id": body.get("placeId", body.get("place_id")),
            "scan_id": body.get("scanId", body.get("scan_id")),
        }
    if not params.keys() & set(_SLOTS):
        return None
    rows = owners_of(db, params)
    if not rows:
        return None
    slot, _, owner = rows[0]
    if slot in ("scene_id", "place_id"):
        request.state.scene_owner = owner
    return owner


def identify(request: Request, settings: Settings, session: Callable[[], Session]) -> Caller:
    if getattr(request.state, "api_credential", None) == "agent":
        # scope_agent_request already matched and removed the modeling bearer.
        return Caller("agent", FOUNDER_ACCOUNT_ID)
    scheme, supplied = get_authorization_scheme_param(request.headers.get("authorization"))
    if scheme.lower() != "bearer" or not supplied:
        return Caller("anonymous", None)
    token = settings.api_write_token
    if token and hmac.compare_digest(supplied.encode(), token.encode()):
        if settings.staff_login and (
            "origin" in request.headers or "sec-fetch-mode" in request.headers
        ):
            raise ForbiddenError("Use staff sign-in.")
        return Caller("operator", FOUNDER_ACCOUNT_ID)
    service = service_of(settings, supplied)
    if service is not None:
        if settings.staff_login and any(
            key in ("origin", "referer") or key.startswith("sec-fetch-") for key in request.headers
        ):
            raise ForbiddenError("Service access only.")
        return Caller("service", None, service=service)
    if supplied.startswith(place_keys.PREFIX):
        grant = place_keys.authenticate(session(), supplied, organizations=settings.organizations)
        return Caller("place-key", grant.owner_id, place_key=grant)
    if settings.organizations and supplied.startswith(LINK_PREFIX):
        return _link_caller(session(), supplied)
    if customer_auth.enabled(settings) and customer_auth.looks_like_jwt(supplied):
        claims = customer_auth.claims_of(supplied, settings)
        if (
            not settings.organizations
            and not settings.auth_self_hosted
            and request.url.path not in {V1 + "/privacy/pending", V1 + "/privacy/cancel"}
        ):
            customer = customer_auth.account_for(
                session(), settings, claims, admit=lambda: _admit(request, settings, session())
            )
            return Caller("customer", customer.account_id, age_confirmed=customer.age_confirmed)

        # A switch rollback cannot reopen a home during its cancellation window.
        db = session()
        selected = request.headers.getlist("x-organization")
        if request.url.path in (V1 + "/privacy/pending", V1 + "/privacy/cancel"):
            from app.models.privacy import AccountErasure

            principal = identity.principal_id(str(claims["iss"]), str(claims["sub"]))
            from app.models.signin import SigninLink, SigninSession

            link = db.get(SigninLink, principal) if settings.auth_self_hosted else None
            pending = db.scalar(
                select(AccountErasure)
                .join(Person)
                .where(Person.id == link.person_id if link else Person.principal_id == principal)
            )
            if pending:
                if settings.auth_self_hosted and (
                    not link
                    or link.revoked
                    or link.hosted != ("sid" in claims)
                    or link.subject != claims["sub"]
                    or (
                        link.hosted
                        and not db.scalar(
                            select(SigninSession.sid).where(
                                SigninSession.sid == claims["sid"],
                                SigninSession.subject == link.subject,
                                SigninSession.expires_at > utcnow(),
                            )
                        )
                    )
                ):
                    raise UnauthorizedError("Sign in again.")
                if (request.method, request.url.path) not in {
                    ("GET", V1 + "/privacy/pending"),
                    ("POST", V1 + "/privacy/cancel"),
                }:
                    raise UnauthorizedError("Deletion pending.")
                if len(selected) > 1 or (selected and _uuid(selected[0]) != pending.account_id):
                    raise NotFoundError("organization", "")
                return Caller(
                    "customer", pending.account_id, person_id=pending.person_id, role="owner"
                )
            if not settings.rights:
                raise NotFoundError("deletion", "")
        if settings.organizations:
            db = session()
            audit.context(db, request)
            # Identity is verified before resolving the selected membership.
            request.state.customer_sign_in = True
            if len(selected) > 1:
                raise NotFoundError("organization", "")
            person, org, role, email, login, missing = organizations.resolve(
                db,
                settings,
                claims,
                selected[0] if selected else None,
                lambda: _admit(request, settings, db),
                personal=(request.method, request.url.path) in PERSONAL_ROUTES,
                object_owner=None if selected else object_owner(request, db),
                allow_deleted=bool(selected)
                and (
                    request.url.path == V1 + "/organization/cancel-deletion"
                    or (
                        settings.billing != "off"
                        and request.url.path in (V1 + "/billing", V1 + "/billing/open")
                    )
                ),
            )
            return Caller(
                "customer",
                org.id,
                age_confirmed=person.age_confirmed_at is not None
                and (
                    not settings.rights
                    or (person.age_minimum or 0) >= 18
                    or org.id == FOUNDER_ACCOUNT_ID
                ),
                person_id=person.id,
                subject=str(claims["sub"]),
                email=email,
                role=role,
                suspended=org.suspended_at is not None,
                read_only=entitlements.read_only(settings, org),
                activity_log=entitlements.limits(
                    settings, entitlements.plan_for(settings, org)
                ).activity_log,
                signin_session=str(claims.get("sid", "")) if settings.auth_self_hosted else None,
                signin_method=login,
                missing_policy=missing,
                receipt=recent_signin.verified(settings, person.principal_id, person.id, request),
                auth_time=stamp if type(stamp := claims.get("auth_time")) is int else None,
            )
        customer = customer_auth.account_for(
            session(), settings, claims, admit=lambda: _admit(request, settings, session())
        )
        return Caller("customer", customer.account_id, age_confirmed=customer.age_confirmed)
    if supplied.startswith("hex_browser_"):
        return Caller("browser", FOUNDER_ACCOUNT_ID)
    if supplied.startswith(handoff.FORMAT_VERSION + "."):
        # Good for one capture's uploads, whoever owns it. The routes verify it again.
        capture_id = _uuid(request.path_params.get("capture_id"))
        if capture_id is not None:
            handoff.verify(
                handoff.key_for(settings), supplied, capture_id=capture_id, now=int(time.time())
            )
            owner = session().scalar(select(Capture.owner_id).where(Capture.id == capture_id))
            if settings.organizations and owner:
                device_owner(session(), owner)
            return Caller("device", owner or FOUNDER_ACCOUNT_ID)
    # Phone key, Tapo bridge code: the routes verify these.
    return Caller("device", FOUNDER_ACCOUNT_ID)


def device_owner(db: Session, owner: uuid.UUID) -> None:
    """A device credential follows the organization's availability."""
    from app.services import tenant_totals

    if tenant_totals.scoped(db):
        if not tenant_totals.total(db, "available", who=owner):
            raise ForbiddenError("Organization unavailable.")
        return
    account = db.get(Account, owner, populate_existing=True)
    if not account or account.suspended_at or account.deleted_at:
        raise ForbiddenError("Organization unavailable.")


def _admit(request: Request, settings: Settings, db: Session) -> None:
    """Before a new customer account is made: one network's bucket, then the daily total."""
    limits_of(request).new_accounts.take(client_key(request, settings))
    usage.admit_new_account(db, settings)


def live_service_key(write_token: str) -> str:
    """Kept equal to scene_room.py's by a test on each side."""
    return hmac.new(write_token.encode(), b"worldops live services", hashlib.sha256).hexdigest()


def service_keys(settings: Settings) -> dict[str, str]:
    """name -> sha256 hex, from API_SERVICE_KEYS="live=<sha256>,other=<sha256>", and the
    cloud runner's own setting. Without a `live` one, the live services' key is derived from
    the write token, as .github/scripts/scene_room.py does when it gives it to them: the write
    token itself is the founder's and does not reach a customer's or visitor's place."""
    pairs = (
        item.split("=", 1) for item in (settings.api_service_keys or "").split(",") if "=" in item
    )
    keys = {name.strip(): digest.strip().lower() for name, digest in pairs}
    if not settings.staff_login and settings.api_write_token and "live" not in keys:
        key = live_service_key(settings.api_write_token)
        keys["live"] = hashlib.sha256(key.encode()).hexdigest()
    if settings.agent_runner_key_sha256:
        keys["agent-runner"] = settings.agent_runner_key_sha256.strip().lower()
    return keys


def service_of(settings: Settings, supplied: str) -> str | None:
    if len(supplied) < 32:
        return None
    mine = hashlib.sha256(supplied.encode()).hexdigest()
    for name, digest in service_keys(settings).items():
        if name in SERVICE_SCOPES and hmac.compare_digest(mine, digest):
            return name
    return None


LINK_PREFIX = "tv_view_"
RANK = {"owner": 4, "admin": 3, "editor": 2, "viewer": 1}
PERSONAL_ROUTES = {
    ("GET", V1 + "/me"),
    ("GET", V1 + "/people/me"),
    ("GET", V1 + "/organizations"),
    ("POST", V1 + "/me/age"),
    ("DELETE", V1 + "/me"),
    ("POST", V1 + "/organization/leave"),
}

PRIVACY_ROUTES = {
    ("GET", V1 + "/privacy/export/{part}"): "viewer",
    ("POST", V1 + "/privacy/cancel"): "viewer",
    ("GET", V1 + "/privacy"): "viewer",
    ("POST", V1 + "/privacy"): "viewer",
    ("GET", V1 + "/privacy/pending"): "viewer",
    ("POST", V1 + "/privacy/agree"): "viewer",
}
# These upload operations require an existing parent before checking the upload token.
_EXISTING_UPLOADS = {
    ("POST", V1 + "/captures/{capture_id}/upload-progress"),
    ("POST", V1 + "/captures/{capture_id}/files/{file_id}/abort"),
    ("POST", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}/complete"),
}

_RECORDING = _compile(
    [
        ("POST", V1 + "/guest-scans/import"),
        ("POST", V1 + "/guest-scans"),
        ("POST", V1 + "/phone/captures"),
        ("POST", V1 + "/places/phone"),
        ("POST", V1 + "/scenes/phone"),
        ("POST", V1 + "/places/pairing"),
        ("POST", _PLACE + "/pairing"),
        ("POST", V1 + "/places/pairing/redeem"),
        ("POST", _PLACE + "/browser-camera"),
        ("POST", _PLACE + "/browser-camera/{sensor_id}/recordings"),
        ("PUT", V1 + "/captures/bundles/{bundle_id}"),
        ("PUT", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}"),
        ("PUT", V1 + "/captures/{capture_id}/bundle-upload"),
        ("POST", V1 + "/captures/{capture_id}/files"),
        ("POST", V1 + "/captures/{capture_id}/files/{file_id}/parts"),
        ("POST", V1 + "/captures/{capture_id}/files/{file_id}/complete"),
        ("POST", V1 + "/captures/bundles/{bundle_id}/segments/{segment_id}/complete"),
    ]
)
ORGANIZATION_ROUTES = {
    **PRIVACY_ROUTES,
    ("POST", V1 + "/me/verify"): "viewer",
    ("POST", V1 + "/guest-scans/import"): "editor",
    ("POST", V1 + "/shares/open"): "viewer",
    ("GET", V1 + "/people/me"): "viewer",
    ("PATCH", V1 + "/people/me"): "viewer",
    ("GET", V1 + "/organizations"): "viewer",
    ("POST", V1 + "/organizations"): "viewer",
    ("PATCH", V1 + "/organization"): "owner",
    ("DELETE", V1 + "/organization"): "owner",
    ("POST", V1 + "/organization/transfer"): "owner",
    ("POST", V1 + "/organization/cancel-deletion"): "owner",
    ("POST", V1 + "/organization/leave"): "viewer",
    ("GET", V1 + "/memberships"): "admin",
    ("PATCH", V1 + "/memberships/{person_id}"): "admin",
    ("DELETE", V1 + "/memberships/{person_id}"): "admin",
    ("GET", V1 + "/invites"): "admin",
    ("POST", V1 + "/invites"): "admin",
    ("POST", V1 + "/invites/{invite_id}/resend"): "admin",
    ("DELETE", V1 + "/invites/{invite_id}"): "admin",
    ("POST", V1 + "/invites/accept"): "viewer",
    ("GET", _PLACE + "/shares"): "editor",
    ("POST", _PLACE + "/shares"): "editor",
    ("POST", _PLACE + "/links"): "editor",
    ("DELETE", _PLACE + "/shares/{share_id}"): "editor",
    ("GET", V1 + "/activity"): "admin",
    ("GET", V1 + "/activity.csv"): "admin",
    ("GET", V1 + "/entitlements"): "viewer",
    ("GET", V1 + "/billing"): "admin",
    ("POST", V1 + "/billing/open"): "admin",
}
# Also public for visitors and the phone holding the separate upload link.
_REQUEST_ROLES = {
    ("POST", V1 + "/scan-requests"): "editor",
    ("POST", V1 + "/scan-requests/video"): "editor",
    ("POST", V1 + "/scan-requests/video/finish"): "editor",
    ("POST", V1 + "/scan-requests/video/status"): "viewer",
}
CUSTOMER_ROUTES = [*_LEGACY_CUSTOMER_ROUTES, *ORGANIZATION_ROUTES, *_REQUEST_ROLES]
_VIEW_POSTS = {
    V1 + "/organization/leave",
    _SCENE + "/token",
    V1 + "/me/age",
    V1 + "/live/wake",
    V1 + "/places/phone/history",
    V1 + "/places/phone/stored",
}
ROLE_TABLE = {
    (m, p): "viewer" if m == "GET" or (m == "POST" and p in _VIEW_POSTS) else "editor"
    for m, p in _LEGACY_CUSTOMER_ROUTES
}
ROLE_TABLE.update(
    {
        **ORGANIZATION_ROUTES,
        **_REQUEST_ROLES,
        ("DELETE", V1 + "/me"): "owner",
        ("POST", V1 + "/me/founder"): "owner",
        ("GET", _PLACE + "/keys"): "editor",
        ("GET", _PLACE + "/browser-camera"): "editor",
        ("GET", _SCENE + "/tapo"): "editor",
        ("GET", _PLACE + "/support"): "admin",
        ("POST", _PLACE + "/support"): "admin",
        ("DELETE", _PLACE + "/support/{grant_id}"): "admin",
        **{route: "editor" for route in _RUN_OWNER},
    }
)
SHARED_ROUTES = {
    route: "viewer"
    for route in place_keys.SCOPES["place:view"]
    if not route[1].endswith("/browser-camera")
}
SHARED_ROUTES.update(
    {
        ("PATCH", _PLACE): "editor",
        ("PATCH", _SCENE): "editor",
        ("POST", _SCENE + "/build"): "editor",
        ("POST", _SCAN + "/improve"): "editor",
        ("GET", _SCAN + "/improve-options"): "editor",
        ("POST", _PLACE + "/scenes/{group}/pose"): "editor",
        ("POST", _PLACE + "/placements/{batch}/undo"): "editor",
        _CALIBRATE: "editor",
        ("DELETE", _SCAN): "editor",
        ("POST", _SCAN + "/restore"): "editor",
        ("DELETE", _PLACE + "/scans/{scan_id}"): "editor",
        ("POST", _PLACE + "/scans/{scan_id}/restore"): "editor",
    }
)


def _link_caller(db: Session, token: str) -> Caller:
    match = db.execute(
        select(PlaceShare, Account)
        .join(Account)
        .join(ShareSession, ShareSession.share_id == PlaceShare.id)
        .join(Scene, Scene.id == PlaceShare.scene_id)
        .where(
            ShareSession.session_hash == place_keys.digest(token),
            PlaceShare.expires_at > utcnow(),
            Scene.owner_id == Account.id,
            Scene.deleted_at.is_(None),
            Account.deleted_at.is_(None),
            Account.suspended_at.is_(None),
        )
    ).first()
    if not match or not match[1].settings.get("linksAllowed", True):
        raise UnauthorizedError("Link unavailable.")
    return Caller("customer", match[1].id, role="viewer", shared_place=match[0].scene_id)


def _exit_or_payment(operation: tuple[str, str]) -> bool:
    return operation in {
        ("GET", V1 + "/billing"),
        ("POST", V1 + "/me/verify"),
        ("POST", V1 + "/billing/open"),
        ("DELETE", V1 + "/me"),
        ("DELETE", V1 + "/organization"),
        ("DELETE", V1 + "/memberships/{person_id}"),
        ("DELETE", V1 + "/invites/{invite_id}"),
        ("DELETE", _PLACE + "/shares/{share_id}"),
        ("DELETE", _PLACE + "/keys/{key_id}"),
        ("DELETE", _PLACE + "/support/{grant_id}"),
        ("POST", V1 + "/invites/accept"),
        ("POST", V1 + "/organization/cancel-deletion"),
    }


def _blocked(operation: tuple[str, str], caller: Caller) -> bool:
    method, path = operation
    if caller.kind == "service":
        # Completion handlers independently require the accepted job and its lease.
        return method != "GET" and operation not in {
            ("POST", _SCENE + "/draw/jobs/{draw_id}/" + action)
            for action in ("progress", "heartbeat", "finish", "fail")
        }
    if method == "GET" or _exit_or_payment(operation):
        return False
    if method == "DELETE" and path in {_PLACE, _SCENE, _SCAN, _PLACE + "/scans/{scan_id}"}:
        return False
    if method == "POST" and path in _VIEW_POSTS:
        return bool(caller.place_key and "sensor:publish" in caller.place_key.scopes)
    return True


def _authorize(request: Request, caller: Caller, operation: tuple[str, str], lazy: LazyDb) -> None:
    settings: Settings = request.app.state.settings
    billing = settings.billing != "off"
    required = ROLE_TABLE.get(operation)
    if not required:
        raise ForbiddenError("Not available to your account.")
    params = request.path_params
    place = _uuid(params.get("scene_id", params.get("place_id")))
    if caller.shared_place:
        if place != caller.shared_place or SHARED_ROUTES.get(operation) != "viewer":
            raise NotFoundError("place", place)
        return
    if place:
        db = lazy()
        owner = getattr(request.state, "scene_owner", None) or db.scalar(
            select(Scene.owner_id).where(Scene.id == place)
        )
        if owner is None:
            raise NotFoundError("place", place)
        if owner != caller.owner_id:
            share_role = SHARED_ROUTES.get(operation)
            if not share_role or not caller.email or "x-organization" in request.headers:
                raise NotFoundError("place", place)
            match = db.execute(
                select(
                    PlaceShare,
                    Account,
                    func.signin_requirement(
                        Account.id, "viewer", caller.signin_method, caller.email
                    ).label("signin_allowed_after")
                    if caller.signin_session is not None
                    else literal(None),
                )
                .join(Account, Account.id == PlaceShare.account_id)
                .join(Scene, Scene.id == PlaceShare.scene_id)
                .where(
                    PlaceShare.scene_id == place,
                    PlaceShare.account_id == owner,
                    Scene.deleted_at.is_(None),
                    PlaceShare.email == caller.email,
                )
            ).first()
            if not match:
                raise NotFoundError("place", place)
            grant, org, required_step = match
            if (
                grant.person_id not in (None, caller.person_id)
                or RANK[grant.role] < RANK[share_role]
            ):
                raise NotFoundError("place", place)
            if org.deleted_at or (
                entitlements.read_only(settings, org) and _blocked(operation, caller)
                if billing
                else org.suspended_at and operation[0] != "GET"
            ):
                raise NotFoundError("place", place)
            if required_step:
                raise ForbiddenError("Use your organization's sign-in method.", code=required_step)
            if grant.person_id is None:
                claimed = db.scalar(
                    update(PlaceShare)
                    .where(
                        PlaceShare.id == grant.id,
                        PlaceShare.person_id.is_(None),
                        PlaceShare.email == caller.email,
                        PlaceShare.role == grant.role,
                    )
                    .values(person_id=caller.person_id)
                    .returning(PlaceShare.id)
                )
                if (
                    not claimed
                    and db.scalar(
                        select(PlaceShare.person_id).where(
                            PlaceShare.id == grant.id,
                            PlaceShare.email == caller.email,
                            PlaceShare.role == grant.role,
                        )
                    )
                    != caller.person_id
                ):
                    raise NotFoundError("place", place)
                audit.context(db, request)
                if claimed:
                    audit.record(db, owner, "share.claimed", grant.id)
                db.commit()
            caller.shared_place, caller.owner_id = place, owner
            return
    if RANK.get(caller.role, 0) < RANK[required]:
        if (
            place
            and (scan := _uuid(params.get("scan_id")))
            and lazy().scalar(select(SceneScan.scene_id).where(SceneScan.id == scan)) != place
        ):
            raise NotFoundError("scan", scan)
        raise ForbiddenError("Insufficient role.")
    if operation[1] in (V1 + "/activity", V1 + "/activity.csv") and not caller.activity_log:
        raise ForbiddenError("Activity unavailable.")
    if billing:
        caller.allow_suspended = _exit_or_payment(operation)
        if (
            caller.read_only
            and _blocked(operation, caller)
            # The discriminated privacy action rechecks the locked organization.
            and operation not in {("POST", V1 + "/privacy"), ("POST", V1 + "/privacy/cancel")}
        ):
            raise ForbiddenError("Organization is read only.")
    elif (
        caller.suspended
        and operation[0] != "GET"
        and operation[1] not in _VIEW_POSTS
        and operation != ("DELETE", V1 + "/me")
        and operation != ("POST", V1 + "/me/verify")
        # The handler locks and checks suspension again for every non-deletion choice.
        and operation != ("POST", V1 + "/privacy")
    ):
        raise ForbiddenError("Organization suspended.")


def lock_member(
    db: Session,
    caller: Caller,
    *,
    leaving: bool = False,
    for_update: bool = True,
    billing: bool = False,
) -> Account:
    """Serialize changes per tenant and fail if authority changed after the gate."""
    assert caller.owner_id and caller.person_id
    org = organizations.locked(
        db,
        caller.owner_id,
        allow_suspended=caller.allow_suspended or leaving,
        for_update=for_update,
        allow_deleted=billing and caller.role == "owner",
    )
    member = db.scalar(
        select(Membership)
        .join(Person)
        .where(
            Membership.account_id == org.id,
            Membership.person_id == caller.person_id,
            Person.deleted_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    if member is None or member.role != caller.role:
        raise NotFoundError("membership", "")
    return org


def gate(
    request: Request, settings: SettingsDep, lazy: Annotated[LazyDb, Depends(lazy_db)]
) -> None:
    try:
        _judge(request, settings, lazy)
    finally:
        # Before the handler takes its own connection. A request that held both could wait
        # for one that another such request held: 15 at once stopped the whole API.
        lazy.close()


def _judge(request: Request, settings: Settings, lazy: LazyDb) -> None:
    caller = identify(request, settings, lazy)
    request.state.caller = caller
    method, path = request.method, request.scope.get("path", "")
    if path.startswith("/v1/"):  # the unpublished alias of the same handlers (main.py)
        path = "/api" + path
    operation = (method, path)
    if settings.staff_login and path.startswith(V1 + "/staff/"):
        # Only the hosted issuer can supply a signed sid. resolve() binds
        # that subject and session to the live method and person.
        if (
            method != "POST"
            or not caller.person_id
            or not caller.age_confirmed
            or not caller.email
            or caller.signin_method.partition(":")[0] not in {"totp", "backup"}
        ):
            raise ForbiddenError("Two-step staff sign-in required.")
        staff.authorize(lazy(), caller.person_id, path.removeprefix(V1 + "/staff/"))
        return
    if settings.organizations:
        # Use the matched route template. A literal child must never inherit the
        # permissions of a path parameter that would match the same text.
        template = request.scope["route"].path_format
        if not template.startswith(V1 + "/"):
            template = "/api" + template if template.startswith("/v1/") else V1 + template
        operation = (method, template.replace("{place_id}", "{scene_id}"))
        if settings.billing != "off" and operation == ("POST", V1 + "/billing/webhook"):
            if caller.kind != "anonymous":
                raise ForbiddenError("Provider delivery only.")
            return
        if settings.rights:
            if operation == ("GET", V1 + "/privacy/capabilities"):
                return
            if operation == ("POST", V1 + "/privacy/records") and (
                caller.kind != "operator" or settings.staff_login
            ):
                raise ForbiddenError("Staff required.")
            if (
                caller.person_id
                and operation
                not in {
                    ("GET", V1 + "/privacy/pending"),
                    ("POST", V1 + "/privacy/cancel"),
                    ("POST", V1 + "/privacy/agree"),
                    ("GET", V1 + "/privacy"),
                    ("POST", V1 + "/privacy"),
                    ("GET", V1 + "/privacy/export/{part}"),
                    ("DELETE", V1 + "/me"),
                    ("GET", V1 + "/me"),
                    ("POST", V1 + "/me/age"),
                    ("POST", V1 + "/me/verify"),
                }
                and settings.legal_live
                and consents.pending(lazy(), settings, caller.person_id)
            ):
                raise ForbiddenError("Agreement required.")
            if _matches(_RECORDING, method, path):
                if caller.person_id:
                    agreed = bool(
                        consents.current(
                            lazy(), caller.person_id, consents.RECORDING, settings.recording_version
                        )
                    )
                else:
                    agreed = bool(
                        settings.recording_version
                        and request.headers.get("x-recording-consent") == settings.recording_version
                    )
                if not agreed:
                    raise ForbiddenError("Recording consent required.")
        if operation == ("POST", V1 + "/shares/open") and caller.kind == "anonymous":
            return
        if operation in ORGANIZATION_ROUTES and (caller.kind != "customer" or not caller.person_id):
            raise ForbiddenError("Sign in to continue.")
    if method == "OPTIONS":
        return
    if (
        caller.kind in ("device", "browser", "agent")
        and settings.api_write_token
        and not _credential_holds(request, settings, lazy, caller, method, path)
    ):
        # Nobody verified it, so it is worth no more than no credential at all.
        caller = request.state.caller = Caller("anonymous", None)
    if caller.kind == "anonymous":
        # Writes are open on a development checkout with no token (deps.require_write_token);
        # reads follow the same switch. Production always has a token (main.create_app).
        if not settings.api_write_token or _matches(PUBLIC, method, path):
            return
        if settings.scan_lockdown == "full" or (
            settings.scan_lockdown == "compat" and not _matches(COMPAT_READS, method, path)
        ):
            raise UnauthorizedError("Sign in to continue.")
        # Reads the founder's places as before; never a customer's, and never by a grant.
        caller.owner_id = FOUNDER_ACCOUNT_ID
    if caller.kind == "customer":
        if not settings.organizations and not _matches(_CUSTOMER, method, path):
            raise ForbiddenError("Not available to your account.")
        if not caller.age_confirmed and not _matches(_BEFORE_AGE, method, path):
            raise ForbiddenError("Confirm your age to continue.")
        if settings.organizations:
            _authorize(request, caller, operation, lazy)
        caller.customer_route = True
    if caller.kind == "place-key":
        assert caller.place_key is not None
        place_keys.allow(caller.place_key, method, path, request.path_params)
    if (
        settings.billing != "off"
        and caller.kind in ("place-key", "device")
        and caller.owner_id
        and _blocked(operation, caller)
    ):
        org = lazy().get_one(Account, caller.owner_id)
        if entitlements.read_only(settings, org):
            raise ForbiddenError("Organization is read only.")
    owner_only = _matches(_OWNER_ONLY, method, path)
    placement = _matches(_PLACEMENT, method, path)
    if (owner_only or (placement and caller.kind != "service")) and caller.kind not in (
        "operator",
        "customer",
    ):
        raise ForbiddenError("Only the place owner can do this.")
    if caller.kind == "service":
        if not _matches(SERVICE_SCOPES[caller.service or ""], method, path):
            raise ForbiddenError("Outside this service's scope.")
        if settings.billing != "off" and _blocked(operation, caller):
            scene = _uuid(request.path_params.get("scene_id", request.path_params.get("place_id")))
            if scene:
                target = lazy().scalar(
                    select(Account)
                    .join(Scene, Scene.owner_id == Account.id)
                    .where(Scene.id == scene)
                )
                if target and (target.deleted_at or entitlements.read_only(settings, target)):
                    raise ForbiddenError("Organization is read only.")
        return
    params = dict(request.path_params)
    # _authorize already checked this scene, including direct grants. Keep
    # the composite checks for nested ids (e.g. another scene's scan).
    checked_scene = (
        settings.organizations
        and caller.kind == "customer"
        and bool(_uuid(params.get("scene_id", params.get("place_id"))))
        and len(set(params).intersection(_SLOTS)) == 1
    )
    if not checked_scene and any(slot in params for slot in _SLOTS):
        if settings.organizations and caller.founder:
            audit.context(lazy(), request)
        _check_owners(
            lazy(),
            caller,
            params,
            method,
            path,
            require_upload=settings.organizations and operation in _EXISTING_UPLOADS,
            allow_support=not (settings.staff_login or owner_only or placement),
        )
    # The founder's own sign-in builds without a cap, like the founder's keys.
    exempt = caller.owner_id == FOUNDER_ACCOUNT_ID and (
        not settings.organizations or (caller.role == "owner" and not caller.shared_place)
    )
    if caller.kind == "customer" and not exempt:
        kind = next((k for k, routes in _COSTLY.items() if _matches(routes, method, path)), None)
        if kind is not None:
            assert caller.owner_id is not None
            db = lazy()
            usage.spend(db, settings, caller.owner_id, kind, person_id=caller.person_id)
            db.commit()


def _bearer(request: Request) -> str:
    return get_authorization_scheme_param(request.headers.get("authorization"))[1]


def _credential_holds(
    request: Request,
    settings: Settings,
    lazy: LazyDb,
    caller: Caller,
    method: str,
    path: str,
) -> bool:
    """Whether this route's handler, or this gate, verifies the bearer behind `caller`."""
    if caller.kind == "agent":
        if getattr(request.state, "agent_allowed", False) or _matches(PUBLIC, method, path):
            return True
        raise ForbiddenError("Outside the modeling worker's scope.")
    if _matches(_VERIFIED_BY_ROUTE[caller.kind], method, path):
        return True
    if caller.kind != "device":
        return False
    if settings.land_auth_mode == "oidc" and _WORKSPACE.match(path):
        identity.verify_token(_bearer(request), settings)
        return True
    of_place = _matches(PHONE_PLACE_READS, method, path)
    if not of_place and not _matches(PHONE_READS, method, path):
        return False
    if settings.scan_lockdown == "off" or not phone_key.enabled(settings):
        return False
    try:
        check_phone_key(request, settings, _bearer(request))
        if of_place:
            caller.phone_place = _phone_sees(lazy, request)
            return caller.phone_place
    except (UnauthorizedError, InvalidInputError):
        return False
    return True


def _phone_sees(lazy: LazyDb, request: Request) -> bool:
    place, device = _uuid(request.path_params.get("scene_id")), device_hash(request)
    if place is None or device is None:
        return False
    seen = browser_pairing.places(device).where(PhonePlace.scene_id == place)
    return lazy().scalar(seen) is not None


def _check_owners(
    db: Session,
    caller: Caller,
    params: dict[str, object],
    method: str,
    path: str,
    *,
    allow_support: bool = True,
    require_upload: bool = False,
) -> None:
    rows = owners_of(db, params)
    if require_upload and not rows:
        slot = "bundle_id" if "bundle_id" in params else "capture_id"
        raise NotFoundError(slot.removesuffix("_id"), params[slot])
    for slot, value, owner in rows:
        if owner == caller.owner_id:
            continue
        # The modeling worker runs on our personal plans: a support grant is not for it,
        # nor for a phone that once made the place.
        granted = (
            allow_support and caller.founder and caller.kind != "agent" and not caller.phone_place
        )
        place = _place_of(db, slot, value) if granted else None
        grant = _grant(db, place, owner) if place is not None else None
        if grant is None:
            raise NotFoundError(slot.removesuffix("_id"), value)
        audit.record(db, owner, "support.visit", place)
        caller.granted[place] = grant  # type: ignore[index]
        db.add(
            AccessLog(
                owner_id=owner,
                scene_id=place,
                grant_id=grant,
                credential=caller.kind,
                method=method,
                path=path[:2000],
            )
        )
        db.commit()


def caller_of(request: Request) -> Caller:
    caller = getattr(request.state, "caller", None)
    return caller if isinstance(caller, Caller) else Caller("anonymous", None)


def creator(request: Request) -> uuid.UUID:
    """The account a row made by this request belongs to: the signed-in customer's, else
    the founder's (their keys, paired devices, and an open development checkout)."""
    caller = caller_of(request)
    return caller.owner_id if caller.kind == "customer" and caller.owner_id else FOUNDER_ACCOUNT_ID


def _all_live_places(db: Session) -> list[uuid.UUID]:
    return list(db.scalars(select(Scene.id).where(Scene.deleted_at.is_(None))))


def visible_owners(request: Request, db: Session) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """(owners whose places a list shows in full, extra place ids shown under a grant)."""
    caller = caller_of(request)
    if caller.kind == "anonymous" and not request.app.state.settings.api_write_token:
        # A development checkout with no token is open, as its writes are (gate).
        caller = Caller("operator", FOUNDER_ACCOUNT_ID)
    if caller.kind == "service":
        # Machines see every place; their routes are the scene ones only (SERVICE_SCOPES).
        return [], list(_all_live_places(db))
    if caller.owner_id is None:
        return [], []
    if (
        request.app.state.settings.staff_login or not caller.founder or caller.kind == "agent"
    ):  # an anonymous reader is never the founder
        return [caller.owner_id], []
    now = utcnow()
    granted = list(
        db.scalars(
            select(SupportGrant.scene_id).where(
                SupportGrant.revoked_at.is_(None), SupportGrant.expires_at > now
            )
        )
    )
    return [caller.owner_id], granted


def list_owners(request: Request, db: Session) -> list[uuid.UUID]:
    """Whose rows a list of captures, jobs, sites, assets or artifacts may hold."""
    return visible_owners(request, db)[0]


def require_place_key(*scopes: str) -> Callable[[Request], place_keys.PlaceGrant]:
    """A route dependency for place-key clients (MCP tools, browser cameras): the caller's
    PlaceGrant, with every scope named. The gate has already checked the key's place and
    route; this names what the handler needs, so a key without it gets 403."""

    def dependency(request: Request) -> place_keys.PlaceGrant:
        caller = caller_of(request)
        grant = caller.place_key
        if grant is None:
            raise UnauthorizedError("A place key is required.")
        missing = [scope for scope in scopes if scope not in grant.scopes]
        if missing:
            raise ForbiddenError("This key lacks " + ", ".join(missing) + ".")
        return grant

    return dependency
