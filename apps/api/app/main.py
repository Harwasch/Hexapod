"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import gc
import hmac
import io
import logging
import math
import struct
import time
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES

from app.api.deps import restrict_phone_routes, scope_agent_request
from app.api.gate import gate
from app.api.v1.account import legacy_deletion, organization_deletion
from app.api.v1.ask import router as ask_router
from app.api.v1.modeling import router as modeling_router
from app.api.v1.places import read_view, thumbnail
from app.api.v1.places import router as places_router
from app.api.v1.router import ERROR_RESPONSES, api_v1
from app.api.v1.scene_library import router as scene_library_router
from app.api.v1.scenes import router as scenes_router
from app.api.v1.system import live
from app.api.v1.tapo import router as tapo_router
from app.config import REPO_ROOT, Settings, get_settings
from app.db import get_session_factory
from app.observability import configure_logging, init_sentry
from app.schemas.common import Problem
from app.services import retention_schedule
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    GoneError,
    InvalidInputError,
    KeysUnavailableError,
    NotFoundError,
    UnauthorizedError,
)
from app.services.public_parcels import PublicParcels
from app.services.ratelimit import (
    Limit,
    RateLimited,
    RateLimits,
    TokenBucket,
    client_key,
    limits_of,
)
from app.services.text_encoder import LazyTextEncoder, TextEncoderUnavailableError
from app.services.urls import UrlValidationError
from app.storage import StorageUnavailableError
from app.storage.base import RetryUploadError
from app.worlds.lifecycle import worlds_lifespan

logger = logging.getLogger("twin.api")

API_DESCRIPTION = """
Catalog service for the geospatial digital twin.

* **Sites** — physical places with reality captures, footprints and camera bookmarks.
* **Assets** — derived, renderable delivery assets (3D Tiles) with provenance.
* **Layers** — composable world layers from open data or the user's own sources.
* **Captures** — uploads in progress: source files go browser → object storage over
  presigned multipart URLs, never through this API.
* **Jobs** — pipeline runs over a capture, queued here and executed by a worker.

All geometry is GeoJSON (WGS 84, RFC 7946). All timestamps are ISO 8601.

Catalog reads are public. Land, research, document and workspace routes use the configured
land identity mode and workspace authorization. Catalog mutations require the shared write
token as `Authorization: Bearer <API_WRITE_TOKEN>`, unless the deployment has no token
configured — which production refuses to start without.
"""


def _problem(
    status_code: int,
    title: str,
    detail: str | None = None,
    errors: list[dict[str, object]] | None = None,
    code: str | None = None,
) -> JSONResponse:
    payload = Problem(title=title, status=status_code, detail=detail, errors=errors, code=code)
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


#: Routes open to anyone, and the largest body each accepts (bytes). A parcel lookup's point and
#: radius are well under a hundred; a scan request's outline is up to fifty county parcels'
#: polygons, a few kilobytes each.
PUBLIC_BODY_LIMITS: dict[str, int] = {
    "/api/v1/billing/webhook": 262_144,
    "/api/v1/shares/open": 1024,
    "/api/v1/tapo/device": 1024,
    "/api/v1/places/pairing/browser": 1024,
    "/api/v1/public/": 4_096,
    "/api/v1/guest-scans": 1024,
    # 2,000 characters of reason, each up to 12 bytes as escaped JSON, and the short fields.
    "/api/v1/reports": 32_768,
    "/api/v1/scan-requests/video": 32_768,
    "/api/v1/scan-requests": 262_144,
}
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


#: Each open route's per-client bucket (an attribute of RateLimits), taken in the same middleware
#: as the body cap: before the body is read, so a malformed body spends a token like any other.
PUBLIC_RATE_LIMITS: dict[str, str] = {
    "/api/v1/billing/webhook": "billing_webhooks",
    "/api/v1/shares/open": "share_opens",
    "/api/v1/tapo/device": "bridge_create",
    "/api/v1/tapo/poll": "bridge_poll",
    "/api/v1/places/pairing/browser": "browser_create",
    "/api/v1/places/pairing/browser/poll": "browser_poll",
    "/api/v1/public/parcels/near": "public_parcels",
    "/api/v1/guest-scans": "guest_scans",
    "/api/v1/reports": "reports",
    "/api/v1/scan-requests": "scan_requests",
    "/api/v1/scan-requests/video": "request_videos",
    "/api/v1/scan-requests/video/finish": "request_videos",
    "/api/v1/scan-requests/video/status": "request_videos",
}


def public_body_limit_of(path: str) -> int | None:
    """The body cap for an open route, or None for any other path."""
    for prefix, limit in PUBLIC_BODY_LIMITS.items():
        if path.startswith(prefix):
            return limit
    return None


def _rate_limited(exc: RateLimited) -> JSONResponse:
    response = _problem(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests", str(exc))
    response.headers["Retry-After"] = str(max(1, math.ceil(exc.retry_after_s)))
    return response


def warm_admission() -> None:
    # Exercise Pillow codecs and OpenCV's first SIFT call on a small valid patch.
    jpeg = io.BytesIO()
    Image.new("RGB", (64, 48)).save(jpeg, "JPEG")
    patch = struct.pack("<4sHH4fH", b"T2KF", 1, 1, 1, 1, 0.5, 0.5, 1000) + jpeg.getvalue()
    thumbnail(patch)
    read_view([0, 0, 0, 0, 0, 0, 1], patch)
    try:
        with get_session_factory()() as db:
            db.execute(
                text("SELECT ST_DWithin('POINT(0 0)'::geography, 'POINT(0 0)'::geography, 150)")
            )
    except SQLAlchemyError:
        logger.warning("Admission database warm-up unavailable")


async def warm_routes(app: FastAPI) -> None:
    """Walk every route table once, so the first visitor after a start does not.

    FastAPI builds an included router's matching table on the first request that walks
    it, and a path that matches nothing walks them all: about 0.6 s here, paid by
    whoever opened /scene first after a deploy or a restart. Sent to the router alone,
    without the middleware, so it is not logged or rate limited as a request."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/__warm__",
        "raw_path": b"/__warm__",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 0),
        "app": app,
        "state": {},
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_: MutableMapping[str, Any]) -> None:
        return None

    started = time.perf_counter()
    # The router answers a miss by raising, for the exception middleware to render.
    with suppress(StarletteHTTPException):
        await app.router(scope, receive, send)
    logger.info("route tables built in %.0f ms", (time.perf_counter() - started) * 1000)


DATABASE_ERRORS = (OperationalError, InterfaceError, PoolTimeout)


def connection_failure(error: Exception) -> bool:
    if isinstance(error, PoolTimeout):
        reason = type(error).__name__
    elif isinstance(error, (OperationalError, InterfaceError)):
        state = getattr(error.orig, "sqlstate", None)
        # Connect failures can occur before the driver has a SQLSTATE or a statement.
        if not (
            error.connection_invalidated
            or (not state and not error.statement)
            or (state and state.startswith("08"))
            or state in {"57P01", "57P02", "57P03", "53300"}
        ):
            return False
        reason = type(error.orig).__name__
    else:
        return False
    logger.warning("Database unavailable: %s", reason)
    return True


def unavailable() -> JSONResponse:
    response = _problem(503, "Temporarily unavailable", code="database_unavailable")
    response.headers["Retry-After"] = "60"
    response.headers["Cache-Control"] = "no-store"
    return response


def check_database(app: FastAPI) -> None:
    from app.api.deps import _db
    from app.services.organizations import check_sync

    sessions = app.dependency_overrides.get(_db, _db)()
    try:
        check_sync(next(sessions), app.state.settings)
    finally:
        sessions.close()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if app.state.settings.organizations:
        try:
            check_database(app)
        except DATABASE_ERRORS as error:
            if not app.state.settings.database_outages:
                raise
            if not connection_failure(error):
                raise
            # Never serve application requests before the startup invariant holds.
            app.state.pending_sync = asyncio.Lock()
    warm = app.state.settings.api_warm_start
    if warm:
        await warm_routes(app)
    backups = None
    if app.state.settings.backup_target and app.state.settings.is_production:
        # Production and the test copy only: a checkout's database is nobody's to keep.
        from app.services.db_backup import Scheduler

        backups = Scheduler(app.state.settings)
        backups.start()
    async with worlds_lifespan(app):
        if app.state.settings.livekit_url:
            await asyncio.to_thread(warm_admission)
        if warm:
            # What start-up loaded (~500,000 objects: the modules, the route tables, the
            # schemas) lives for the whole process, and every full collection walked it:
            # 130-180 ms each, every few requests on a place with a long history.
            # Frozen, a full collection only walks what requests allocate (1-5 ms).
            gc.collect()
            gc.freeze()
        purging = retention_schedule.start(app.state.settings, lambda: get_session_factory()())
        privacy = retention_schedule.start_privacy(
            app.state.settings, lambda: get_session_factory()()
        )
        try:
            yield
        finally:
            if privacy is not None:
                privacy.set()
            if purging is not None:
                purging.set()
            if backups:
                backups.stop()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # First: without it the INFO lines below and every `twin.api` line after them went
    # nowhere (see app/observability.py). Sentry before the app is built, which is when
    # its FastAPI integration has to be in place.
    if settings.staff_login and not (settings.organizations and settings.auth_self_hosted):
        raise RuntimeError("STAFF_LOGIN requires ORGANIZATIONS and AUTH_SELF_HOSTED.")
    if settings.staff_login:
        import hashlib
        import re

        from app.api.gate import live_service_key, service_keys

        live_digest = service_keys(settings).get("live", "")
        if not re.fullmatch("[a-f0-9]{64}", live_digest) or (
            settings.api_write_token
            and live_digest
            in {
                hashlib.sha256(secret.encode()).hexdigest()
                for secret in (settings.api_write_token, live_service_key(settings.api_write_token))
            }
        ):
            raise RuntimeError("STAFF_LOGIN requires an independent live key in API_SERVICE_KEYS.")
    configure_logging(settings)
    init_sentry(settings)
    # Fail at startup, not at the first unauthenticated POST. An unset API_WRITE_TOKEN
    # means "writes are open", which is how a fresh checkout and the test suite run with
    # no configuration; this line is what stops that convenience reaching production.
    if settings.is_production and not settings.api_write_token:
        raise RuntimeError(
            "API_WRITE_TOKEN must be set when APP_ENV=production: refusing to start an "
            "internet-facing API whose writes are open."
        )
    if settings.agent_write_token is not None:
        agent = settings.agent_write_token.encode()
        if settings.is_production and len(agent) < 32:
            raise RuntimeError("AGENT_WRITE_TOKEN must be at least 32 bytes in production.")
        if settings.api_write_token and hmac.compare_digest(
            agent, settings.api_write_token.encode()
        ):
            raise RuntimeError("AGENT_WRITE_TOKEN must be distinct from API_WRITE_TOKEN.")
    # The same instinct, one line later. Production with neither TILES_BASE_URL nor a
    # bucket used to log an error and carry on seeding capture URLs against the static
    # mount -- which production disables and this image has no data/tiles to serve
    # anyway. Every one of those URLs 404s in a browser, hours after the deploy, and the
    # only trace is a line in a log nobody is reading. A deployment that cannot serve the
    # thing it exists to serve should not come up.
    if settings.is_production and not settings.tiles_source_configured:
        raise RuntimeError(
            "APP_ENV=production needs somewhere to serve capture tiles from, and has "
            "neither: set OBJECT_STORAGE_ENDPOINT_URL, OBJECT_STORAGE_BUCKET, "
            "OBJECT_STORAGE_ACCESS_KEY and OBJECT_STORAGE_SECRET_KEY (uploads need them "
            "regardless), or set TILES_BASE_URL to the public prefix the tiles are "
            "published under. With neither, every capture would be seeded against the "
            "/api/v1/tiles static mount, which production disables and this image does "
            "not carry -- so every tileset URL would 404."
        )
    # The third refusal, and the one with the widest blast radius. Enabling public access
    # on an R2 bucket exposes the whole bucket -- Cloudflare's own words are that it
    # "allows users to expose the contents of their R2 buckets directly to the Internet",
    # with no prefix scoping, and a custom domain behaves identically. This API keeps raw
    # uploads under `captures/` and every run's frames, logs and checkpoints under
    # `runs/`, so a single bucket with a public URL on it publishes all of that along with
    # the tiles it meant to publish. There is no symptom: the globe works perfectly, and
    # the exposure is visible only to somebody who already has a key. Set
    # OBJECT_STORAGE_PUBLIC_BUCKET to a second bucket and only the objects `register`
    # copies into it are reachable; see app/worker/publish.py.
    if settings.is_production and settings.object_storage_configured:
        if not settings.publish_bucket_configured:
            raise RuntimeError(
                "APP_ENV=production with one bucket in both roles: set "
                "OBJECT_STORAGE_PUBLIC_BUCKET to a bucket other than "
                f"{settings.object_storage_bucket!r}. Making tiles readable means making "
                "the bucket readable -- R2 has no per-prefix public access -- and this "
                "bucket also holds every raw upload under captures/ and every run's "
                "frames, logs and checkpoints under runs/."
            )
        if not settings.object_storage_public_url:
            raise RuntimeError(
                "APP_ENV=production has OBJECT_STORAGE_PUBLIC_BUCKET but no "
                "OBJECT_STORAGE_PUBLIC_URL. Published tiles would be addressed against "
                "the S3 API endpoint, which is not the public hostname and is not a CDN; "
                "set the custom domain the public bucket is served on."
            )
    app = FastAPI(
        lifespan=lifespan,
        dependencies=[Depends(restrict_phone_routes), Depends(gate)],
        title=settings.app_name,
        version="1.0.0",
        description=API_DESCRIPTION,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
    )

    # Every JSON answer leaves compressed when the client accepts it (a place snapshot is
    # ~40 kB of JSON and ~5 kB gzipped; Fly's proxy does not compress). Innermost: the
    # http middlewares added after it re-stream each body, and a streamed body is
    # compressed whatever its size, so outside them a 40-byte answer grew a gzip frame. Not the
    # binary routes: previews and covers are JPEG already, and LOD meshes and tiles are
    # large enough that compressing them per request would cost the API's one shared CPU
    # more than the transfer it saves. Level 6: most of level 9's ratio at a third the CPU.
    app.add_middleware(
        GZipMiddleware,
        minimum_size=1024,
        compresslevel=6,
        exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream"),
    )

    if settings.docs_csp != "off":
        from app.services.docs_csp import docs_policy

        docs_header = "Content-Security-Policy"
        if settings.docs_csp == "report":
            docs_header += "-Report-Only"
        docs_value = docs_policy()

    reports = TokenBucket(Limit(burst=20, per_minute=10))

    @app.middleware("http")
    async def guard_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Enforce modeling scope before any route parses a request body.

        Routes open to anyone (PUBLIC_BODY_LIMITS) take bounded bodies only, refused by
        their declared length before anything reads them: the body is parsed before a
        route's rate limit runs, so the limit alone does not bound what a request costs.
        Added before CORS, so CORS wraps it and a browser can read the refusal."""
        if not scope_agent_request(request, settings):
            return _problem(
                status.HTTP_403_FORBIDDEN, "Forbidden", "Outside the modeling worker's scope."
            )
        path = request.url.path
        if settings.csp_reports and path == "/api/v1/csp-report" and request.method == "POST":
            try:
                reports.take("global")
            except RateLimited as limited:
                return _rate_limited(limited)
            length = request.headers.get("content-length")
            if length is None:
                return Response(status_code=411)
            if not length.isdecimal() or len(length) > 4 or int(length) > 8192:
                return Response(status_code=413)
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > 8192:
                    return Response(status_code=413)
            # Even a directive name is untrusted. Count only, with no client identifier.
            logger.info("CSP violation")
            return Response(status_code=204)
        if path.startswith("/api/v1/shares/open") and not settings.organizations:
            path = ""
        if path.startswith("/api/v1/billing/webhook") and settings.billing == "off":
            path = ""
        bucket = PUBLIC_RATE_LIMITS.get(path)
        if bucket is not None and request.method in BODY_METHODS:
            try:
                getattr(limits_of(request), bucket).take(
                    client_key(request, request.app.state.settings)
                )
            except RateLimited as limited:
                return _rate_limited(limited)
        cap = public_body_limit_of(path)
        if cap is not None and request.method in BODY_METHODS:
            length = request.headers.get("content-length")
            if length is None:
                return _problem(status.HTTP_411_LENGTH_REQUIRED, "Length required", None)
            if not length.isdigit() or int(length) > cap:
                return _problem(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    "Request body too large",
                    f"Requests here may carry at most {cap} bytes.",
                )
        if not settings.database_outages:
            return await call_next(request)
        try:
            pending = app.state.pending_sync
            if pending and path not in ("/healthz", "/api/v1/health/live"):
                if pending.locked():
                    return unavailable()
                async with pending:
                    if app.state.pending_sync:
                        await asyncio.to_thread(check_database, app)
                        app.state.pending_sync = None
            return await call_next(request)
        except DATABASE_ERRORS as error:
            if not connection_failure(error):
                raise
            return unavailable()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            *settings.api_cors_origins,
            *(
                origin
                for site in (
                    settings.globe_site_origin,
                    settings.home_site_origin,
                    settings.design_site_origin,
                )
                if (origin := site.strip().rstrip("/"))
            ),
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # Authorization carries the write token, so the preflight has to allow it or
        # every browser write fails before it is sent.
        allow_headers=[
            "Content-Type",
            "Accept",
            # A finished model is read in parts. Older browsers ask before sending this.
            "Range",
            "Authorization",
            "X-Workspace-ID",
            *(["X-Recording-Consent", "X-Anthropic-Consent"] if settings.rights else []),
            *(["X-Organization", "X-Sign-In-Proof"] if settings.organizations else []),
            "Last-Event-ID",
        ],
        # A handoff-authorised response carries the next token in this header, and a
        # cross-origin phone page cannot read a header the server does not expose --
        # without this line the renewal chain silently breaks the moment the web app is
        # served from an origin other than the API's. Retry-After, so a map layer told "busy"
        # (503) or "too many" (429) waits as long as asked (cesium/TimeLantern.ts). X-Truncated,
        # so a plan list that left older plans out can say so.
        expose_headers=["X-Handoff-Token", "Retry-After", "X-Truncated"],
        max_age=600,
    )

    @app.middleware("http")
    async def timing_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        if settings.docs_csp != "off" and request.url.path in (
            app.docs_url,
            app.swagger_ui_oauth2_redirect_url,
        ):
            response.headers[docs_header] = docs_value
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
        if request.url.path.startswith(("/api/v1/land", "/api/v1/research", "/api/v1/workspaces")):
            response.headers["Cache-Control"] = "private, no-store"
            vary = [
                item.strip() for item in response.headers.get("Vary", "").split(",") if item.strip()
            ]
            response.headers["Vary"] = ", ".join(
                dict.fromkeys([*vary, "Authorization", "X-Workspace-ID"])
            )
        if (
            settings.organizations
            and getattr(getattr(request.state, "caller", None), "kind", None) == "customer"
        ):
            # A finished model names its version, and the browser asks for access before each use.
            if not ("ETag" in response.headers and "no-cache" in response.headers["Cache-Control"]):
                response.headers["Cache-Control"] = "private, no-store"
            response.headers.add_vary_header("Authorization")
            response.headers.add_vary_header("X-Organization")
        if elapsed_ms > 500:
            logger.warning(
                "slow request %s %s took %.0f ms", request.method, request.url.path, elapsed_ms
            )
        return response

    @app.exception_handler(NotFoundError)
    async def not_found_handler(request: Request, exc: NotFoundError) -> JSONResponse:
        if settings.organizations and (
            getattr(request.state, "customer_sign_in", False)
            or getattr(getattr(request.state, "caller", None), "kind", None) == "customer"
            or request.url.path == "/api/v1/shares/open"
        ):
            return _problem(status.HTTP_404_NOT_FOUND, "Not found", "Not found")
        return _problem(status.HTTP_404_NOT_FOUND, "Not found", str(exc), code=exc.code)

    @app.exception_handler(IntegrityError)
    async def integrity_handler(_: Request, exc: IntegrityError) -> JSONResponse:
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "shared_organization"
        ):
            raise exc
        return _problem(
            409, "Conflict", "Choose a new Owner or delete the team.", code="shared_organization"
        )

    @app.exception_handler(ConflictError)
    async def conflict_handler(_: Request, exc: ConflictError) -> JSONResponse:
        return _problem(status.HTTP_409_CONFLICT, "Conflict", str(exc), code=exc.code)

    @app.exception_handler(GoneError)
    async def gone_handler(_: Request, exc: GoneError) -> JSONResponse:
        return _problem(status.HTTP_410_GONE, "Gone", str(exc), code=exc.code)

    @app.exception_handler(ForbiddenError)
    async def forbidden_handler(_: Request, exc: ForbiddenError) -> JSONResponse:
        return _problem(status.HTTP_403_FORBIDDEN, "Forbidden", str(exc), code=exc.code)

    @app.exception_handler(KeysUnavailableError)
    async def unavailable_keys(_: Request, exc: KeysUnavailableError) -> JSONResponse:
        response = _problem(
            503, "Service unavailable", "Retry sign-in shortly.", code="retry_sign_in"
        )
        response.headers["Retry-After"] = "15"
        return response

    @app.exception_handler(UnauthorizedError)
    async def unauthorized_handler(_: Request, exc: UnauthorizedError) -> JSONResponse:
        response = _problem(status.HTTP_401_UNAUTHORIZED, "Unauthorized", str(exc), code=exc.code)
        # RFC 9110 requires this on a 401, and it tells a client which scheme to use.
        response.headers["WWW-Authenticate"] = "Bearer"
        return response

    @app.exception_handler(RateLimited)
    async def rate_limited_handler(_: Request, exc: RateLimited) -> JSONResponse:
        return _rate_limited(exc)

    @app.exception_handler(RetryUploadError)
    async def retry_upload(_: Request, exc: RetryUploadError) -> JSONResponse:
        response = _problem(503, "Try again", code="retry_upload")
        response.headers["Retry-After"] = "5"
        return response

    @app.exception_handler(StorageUnavailableError)
    async def storage_handler(_: Request, exc: StorageUnavailableError) -> JSONResponse:
        return _problem(status.HTTP_503_SERVICE_UNAVAILABLE, "Object storage unavailable", str(exc))

    @app.exception_handler(TextEncoderUnavailableError)
    async def text_encoder_handler(_: Request, exc: TextEncoderUnavailableError) -> JSONResponse:
        return _problem(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Search by meaning unavailable", str(exc)
        )

    @app.exception_handler(UrlValidationError)
    async def url_handler(_: Request, exc: UrlValidationError) -> JSONResponse:
        return _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid URL", str(exc))

    @app.exception_handler(InvalidInputError)
    async def invalid_input_handler(_: Request, exc: InvalidInputError) -> JSONResponse:
        return _problem(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid input", str(exc), code=exc.code
        )

    # Every other ValueError is a bug, not a bad request: a failed parse of something the
    # API produced itself, a pydantic model refusing a row the database already held. It
    # used to be a 422 carrying the bug's own message as if the caller had made it, and
    # logged nowhere. Now it is a 500 that says nothing about the internals, and a log line
    # that says everything -- which, being ERROR with the exception attached, is also what
    # Sentry's logging integration turns into an event where SENTRY_DSN is set. Handled
    # here rather than left to the server-error middleware so the response still passes
    # through CORS and the browser can read the status.
    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        logger.error(
            "unexpected %s on %s %s",
            type(exc).__name__,
            request.method,
            request.url.path,
            exc_info=exc,
            extra={"method": request.method, "path": request.url.path},
        )
        return _problem(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Internal error",
            "Something went wrong on the server. It has been logged.",
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors: list[dict[str, object]] = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg"), "type": e.get("type")}
            for e in exc.errors()
        ]
        return _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "Validation error", None, errors)

    # Read by app.api.deps._settings, so a test app built with explicit settings is
    # governed by them rather than by the process-wide lru_cached environment.
    app.state.settings = settings
    app.state.pending_sync = None
    # Per app rather than per process, for the same reason: a test's app starts with full
    # buckets instead of whatever the previous test left in them.
    app.state.rate_limits = RateLimits()
    # Loaded on the first search, not here (app/services/text_encoder.py).
    app.state.text_encoder = LazyTextEncoder(
        settings.text_encoder_dir if settings.text_encoder_enabled else None,
        threads=settings.text_encoder_threads,
    )
    app.state.public_parcels = PublicParcels()
    app.add_api_route("/healthz", live, include_in_schema=False)
    # Routes are matched in order, and an open page and the live services ask these all day:
    # behind the other 40 routers, finding them cost more CPU than answering.
    for busy in (scenes_router, tapo_router, scene_library_router, modeling_router):
        app.include_router(busy, prefix=api_v1.prefix, include_in_schema=False)
    app.include_router(api_v1)
    app.include_router(
        organization_deletion if settings.organizations else legacy_deletion,
        prefix=api_v1.prefix,
        responses=ERROR_RESPONSES,
    )
    if settings.organizations:
        from app.api.v1.organizations import router as organizations_router

        app.include_router(organizations_router, prefix=api_v1.prefix)
        if settings.rights:
            from app.api.v1.phone_import import router as import_router
            from app.api.v1.privacy import router as privacy_router

            app.include_router(privacy_router, prefix=api_v1.prefix)
            app.include_router(import_router, prefix=api_v1.prefix)
    if not settings.rights:
        # No published Privacy API while off. Keep the two ticket operations until drained.
        from starlette.routing import Route, Router

        from app.api.v1.privacy import RecoveryMount, recovery

        app.router.routes.append(
            RecoveryMount(
                api_v1.prefix + "/privacy",
                Router(
                    routes=[
                        Route("/pending", recovery, methods=["GET"]),
                        Route("/cancel", recovery, methods=["POST"]),
                    ],
                    redirect_slashes=False,
                ),
            )
        )
    if settings.billing != "off":
        from app.api.v1.billing import router as billing_router
        from app.services.stripe import StripeClient

        app.state.billing_client = StripeClient(settings)
        app.include_router(billing_router, prefix=api_v1.prefix)
    if settings.staff_login:
        from app.api.v1.staff import router as staff_router

        app.include_router(staff_router, prefix=api_v1.prefix)
    app.include_router(scenes_router, prefix="/v1", include_in_schema=False)
    app.include_router(places_router, prefix="/v1", include_in_schema=False)
    app.include_router(ask_router, prefix="/v1", include_in_schema=False)
    # **Development only.** Capture tiles kept on a developer's disk
    # (data/tiles/<slug>/<representation>/tileset.json) are served as static 3D Tiles under
    # the API prefix, so the web app's /api proxy covers them with no bucket configured.
    #
    # This mount used to be the *only* way a local capture was reachable, and
    # infra/api.Dockerfile copies apps/api/ and nothing else -- so in the one deployment
    # path the docs describe, `data/tiles` did not exist, this mount was silently absent,
    # and every local capture 404'd. A9 did not patch that by copying tiles into the image;
    # it removed the dependency. A deployment with object storage configured seeds tileset
    # URLs that point at the bucket (app/seed/captures.tiles_base_url), so whether this
    # directory exists no longer decides whether a capture loads.
    #
    # Production is refused the mount outright rather than being allowed to depend on it by
    # accident: an image that happened to carry a stale data/tiles would otherwise serve it.
    tiles_dir = Path(settings.tiles_dir)
    if not tiles_dir.is_absolute():
        tiles_dir = REPO_ROOT / tiles_dir
    if settings.is_production:
        logger.info("tiles are served from object storage; the local static mount is disabled")
    elif tiles_dir.is_dir():
        app.mount("/api/v1/tiles", StaticFiles(directory=str(tiles_dir)), name="tiles")
    return app


app = create_app()
