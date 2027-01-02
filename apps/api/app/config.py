"""Application settings.

Every value can be provided through the environment or a `.env` file at the
repository root. Secrets are never defaulted to real values.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


def repo_root_for(config_module: PurePosixPath | Path) -> Path:
    """The deployment root, given where this module sits.

    `<repo>/apps/api/app/config.py` -> the repository root, four levels up. Only
    development conveniences hang off it: the root `.env`, and a relative `tiles_dir`
    served by the development-only static mount.

    The fallback is not defensive padding. infra/api.Dockerfile is `WORKDIR /app` +
    `COPY apps/api/ ./`, so in the image this file is `/app/app/config.py` -- which has
    three parents, so `parents[3]` raised `IndexError: 3` **at import**. That image could
    never start: `import app.main` failed before a route or a setting was read, a harder
    failure than the tiles 404 A9 set out to remove, and one that hid it entirely. Found
    by reproducing the layout rather than by reading the Dockerfile. In the image this
    returns `/app`, which is what a deployment root means there.
    """
    parents = config_module.parents
    chosen = parents[3] if len(parents) > 3 else parents[1]
    return Path(chosen)


REPO_ROOT = repo_root_for(Path(__file__).resolve())


class Offer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    price: str = Field(min_length=1, max_length=100)
    price_id: str = Field(alias="priceId", pattern=r"^price_[a-zA-Z0-9]+$")
    trial_days: int | None = Field(default=None, alias="trialDays", ge=1, le=730)


Quota = Annotated[int, Field(ge=0, strict=True)]


class BillingPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer: Offer | None = None
    seats: Quota | None = None
    storage_bytes: Quota | None = Field(default=None, alias="storageBytes")
    daily_builds: Quota | None = Field(default=None, alias="dailyBuilds")
    daily_scans: Quota | None = Field(default=None, alias="dailyScans")
    places: Quota | None = None
    owned_teams: Quota | None = Field(default=None, alias="ownedTeams")
    sso: bool = False
    activity_log: bool = Field(default=True, alias="activityLog")


class AuthIssuer(BaseModel):
    issuer: str
    audience: str
    jwks: str
    hosted: bool = False

    @field_validator("issuer", "jwks")
    @classmethod
    def public_endpoint(cls, value: str) -> str:
        from urllib.parse import urlsplit

        u = urlsplit(value)
        if (
            not u.hostname
            or u.username
            or u.password
            or u.fragment
            or u.query
            or not (
                u.scheme == "https"
                or (u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1"})
            )
        ):
            raise ValueError("Invalid sign-in endpoint")
        return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        # Without this, pydantic-settings JSON-decodes complex fields (list[str]) inside the
        # dotenv source, before any validator runs -- so the comma-separated
        # API_CORS_ORIGINS that .env.example documents raises SettingsError and nothing can
        # import. `_split_csv` below is what is meant to parse it.
        enable_decoding=False,
        hide_input_in_errors=True,
    )

    livekit_url: str | None = None
    livekit_api_key: str | None = Field(default=None, repr=False)
    livekit_api_secret: str | None = Field(default=None, repr=False)
    # --- Live pre-wake and GPU budget (app/services/live_wake.py, live_gpu.py) -------------
    # A Fly deploy token scoped to the scene services app, which may start its stopped
    # supervisor machine (scene_room.py stages it). Unset, POST /live/wake reports
    # "unmanaged" and calls nothing: development, and production until it is staged.
    live_services_fly_token: str | None = Field(default=None, repr=False)
    live_services_app: str = "hex-scene-services"
    # The same for the room (scoped to that app): starts it, and lets /scenes/active see a
    # stopped room without waking it through the proxy. Optional: without it the room is
    # woken with a GET of its origin and discovery always asks it.
    live_room_fly_token: str | None = Field(default=None, repr=False)
    live_room_app: str = "hex-scene-room"
    # Builds of scans still being recorded (app/services/live_build.py), all scans together
    # in 24 h. 0 turns them off. A round costs a few cents; a scan has at most four.
    live_mesh_daily: int = Field(default=0, ge=0)
    # Live-preview L4 seconds per UTC day across all scenes (POST /live/gpu). 0: CPU only.
    live_gpu_daily_seconds: float = Field(default=7200.0, ge=0)
    app_name: str = "Digital Twin API"
    environment: str = Field(default="development", alias="APP_ENV")
    database_url: str = "postgresql+psycopg://twin:twin@localhost:5432/twin"
    test_database_url: str = "postgresql+psycopg://twin:twin@localhost:5432/twin_test"
    # libpq connect_timeout for every pooled connection, unless the URL sets one.
    # Bounds the startup warm-up and a request's checkout when Neon is waking.
    database_connect_timeout_s: int = 10
    # Build FastAPI's route tables in the lifespan rather than on the first request
    # (app.main.warm_routes), then freeze the start-up heap out of the garbage collector's
    # reach (app.main.lifespan). Off only in the test suite, which starts an app per test.
    api_warm_start: bool = True
    # How often the API purges places past their restore window from every store
    # (services/retention_schedule.py). Production only; 0 turns it off.
    retention_purge_every_s: float = Field(default=6 * 3600, ge=0)
    # Also purge the founder's own deleted places on that schedule. Off until they say so.
    retention_purge_founder: bool = False
    api_cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    # The earlier globe app's own site (apps/web/sites.ts), allowed to call the API beside
    # API_CORS_ORIGINS. Apart from it because that one is a deployment secret, and because
    # the agent tools (app/api/v1/mcp.py) accept a browser from those origins only.
    globe_site_origin: str = ""
    # The public home page (apps/home). It sends scan requests and their videos from the browser,
    # so that each visitor has a rate limit of their own.
    home_site_origin: str = ""
    # A preview of the whole web app on its own address. Not the agent tools, as above.
    design_site_origin: str = ""
    # When false, user-supplied URLs that resolve to loopback/private hosts are rejected.
    allow_private_urls: bool = True

    object_storage_endpoint_url: str | None = None
    object_storage_bucket: str | None = None
    object_storage_access_key: str | None = None
    object_storage_secret_key: str | None = None
    object_storage_region: str = "us-east-1"
    object_storage_public_url: str | None = None
    # The second bucket: the only one the world can read. Unset means one bucket in both
    # roles, which is how a fresh checkout and the dev MinIO loop run -- and which
    # `create_app` refuses in production, because enabling R2's public access exposes a
    # whole bucket and this one would hold every raw upload. See app/worker/publish.py.
    object_storage_public_bucket: str | None = None

    # The single shared write token (the plan's `API_WRITE_TOKEN`). Unset means this
    # deployment is open for writes, which is how a fresh checkout runs with no
    # configuration at all -- the same way `object_storage_configured` degrades. That is
    # only tolerable outside production, so `create_app` refuses to start when
    # `is_production` and this is empty; see app/main.py.
    api_write_token: str | None = Field(default=None, repr=False)
    #: Machine keys narrower than the write token: "live=<sha256 hex of the key>,...".
    #: Only the hash is configured here. Scopes are in app.api.gate.SERVICE_SCOPES.
    api_service_keys: str | None = Field(default=None, repr=False)
    #: sha256 of our cloud runner's key, on its own so that deploy.yml (target agents) can
    #: set it without reading or replacing the others. Unset, "we run it" isn't ready.
    agent_runner_key_sha256: str = Field(default="", repr=False)
    # Lets a browser join a place as a camera (camera.html, app/api/v1/browser_camera.py):
    # off, owner (the founder's places only, marked as a test version) or on for everyone.
    # Not on until its estimated positions are shown accurate on more than one real scan.
    browser_camera: Literal["off", "owner", "on"] = "off"
    # Drawing is opt-in. List only models served by the live worker, comma separated.
    draw_view: Literal["off", "owner"] = "off"
    draw_models: tuple[Literal["atlas", "worldverse"], ...] = ()
    draw_atlas_picture_cents: int = Field(default=4, ge=0)
    draw_request_cap_cents: int = Field(default=0, ge=0)
    draw_daily_cap_cents: int = Field(default=0, ge=0)
    draw_timeout_seconds: int = Field(default=600, gt=0, le=86400)

    @field_validator("draw_models", mode="before")
    @classmethod
    def draw_model_list(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(dict.fromkeys(v.strip() for v in value.split(",") if v.strip()))
        return value

    # Lets a visitor scan before signing up (/scan, app/services/guest_scans.py), and how many
    # such scans may use the live GPU in 24 h: about $0.05 to $0.10 each (estimated).
    guest_scans: bool = False
    guest_scans_per_day: int = Field(default=50, ge=0)
    live_people: Literal["off", "owner", "on"] = "off"
    live_people_retention_hours: float = Field(default=24, gt=0, allow_inf_nan=False)

    # Alerts in the owner's own words (app/services/alerts.py). On, stills from a place's
    # cameras go to Anthropic when a view changes and the place has an alert. A check with
    # Haiku 5.5 costs about $0.0005 (estimated from list prices, not measured).
    live_alerts: Literal["off", "owner", "on"] = "off"
    alerts_model: str = "claude-haiku-5-5"
    alerts_daily_checks: int = Field(default=2000, ge=0)
    # The most all places' checks together may cost in a UTC day.
    alerts_daily_cap_cents: int = Field(default=500, ge=0)

    @field_validator("live_people", "live_alerts", "agent_customers", mode="before")
    @classmethod
    def off_unless_known(cls, value: object) -> object:
        return value if value in ("owner", "on") else "off"

    # Separate credential scoped to the modeling service (app.api.deps).
    agent_write_token: str | None = Field(default=None, repr=False)
    # The deployed Modal app whose `judge_place` scores proposals from a customer's own
    # agent (services/model_judge.py), e.g. "hex-agent". Unset: propose_model answers
    # judge_unavailable. The cents are the most one call can cost (an L4 for 300 s is
    # about 8), reserved against the scan's 500.
    agent_judge_app: str = ""
    agent_judge_cents: int = Field(default=10, ge=1, le=500)
    #: Customer runs of the modeling agent (docs/agent-customers.md): off, owner (the
    #: founder's account only) or on. Anything else reads as off.
    agent_customers: Literal["off", "owner", "on"] = "off"
    #: The most one run may cost us, and all customers' runs together in 24 h.
    agent_run_cap_cents: int = Field(default=500, ge=1, le=2_000)
    agent_daily_cap_cents: int = Field(default=5_000, ge=0)
    #: Runs on a person's own Claude or ChatGPT plan, per rolling 30 days. It bounds our
    #: machine and judge cost; it is never sold, OpenAI's terms bar charging for it.
    agent_own_ai_runs_per_month: int = Field(default=4, ge=0)
    agent_machine_idle_min: int = Field(default=30, ge=5, le=240)
    agent_machine_max_hours: int = Field(default=24, ge=1, le=24)

    # OIDC workspaces and the legacy single-operator pilot are separate auth modes.
    land_document_workspace_quota_bytes: int = Field(
        default=1024 * 1024 * 1024, ge=20 * 1024 * 1024
    )
    land_solar_workspace_quota_bytes: int = Field(default=256 * 1024**2, ge=1)
    land_raster_workspace_quota_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024, ge=16 * 1024 * 1024
    )
    land_archive_workspace_quota_bytes: int = Field(default=512 * 1024 * 1024, ge=21 * 1024 * 1024)
    land_auth_mode: Literal["pilot", "oidc"] = "pilot"
    #: Scan requests stored in any 24 hours, across all clients, before the form is told to try
    #: later: a cap the per-process rate limits cannot give, and a bound on how fast the table
    #: can grow (app/services/scan_requests.py).
    scan_requests_daily_cap: int = Field(default=200, ge=1)
    #: Told of every new scan request (app/services/request_alerts.py): a Slack incoming webhook,
    #: or an ntfy.sh topic. A secret, since whoever has it can post there. Empty: nobody is told.
    scan_request_alert_url: str = ""
    #: Reports stored in any 24 hours, across all clients (app/services/reports.py).
    reports_daily_cap: int = Field(default=500, ge=1)
    #: How long dissolving a request's outline in PostGIS may take (ms) before it is refused.
    scan_request_clean_timeout_ms: int = Field(default=1_500, ge=1)
    land_oidc_issuer: str | None = None
    land_oidc_audience: str | None = None
    land_oidc_jwks_url: str | None = None

    # Independent rollouts. Billing uses organization membership and audit.
    csp_reports: bool = False
    docs_csp: Literal["off", "report", "enforce"] = "off"
    database_outages: bool = False
    tenant_rls: bool = False
    organizations: bool = False
    organization_plans: dict[str, dict[str, int]] = Field(default_factory=dict)
    customer_owned_teams: int = Field(default=3, ge=0)
    new_teams_per_day: int = Field(default=200, ge=0)
    invite_organization_per_day: int = Field(default=100, ge=0)
    invite_sender_per_day: int = Field(default=30, ge=0)
    invite_address_per_day: int = Field(default=10, ge=0)
    invite_smtp_host: str | None = None
    invite_smtp_port: int = Field(default=465, ge=1, le=65535)
    invite_from: str | None = None
    invite_smtp_user: str | None = None
    invite_smtp_password: SecretStr | None = Field(default=None, repr=False)
    auth_self_hosted: bool = False
    auth_issuers: list[AuthIssuer] = Field(default_factory=list)

    @field_validator("auth_issuers", mode="before")
    @classmethod
    def issuer_list(cls, value: object) -> object:
        return json.loads(value) if isinstance(value, str) else value

    data_export: bool = False
    recording_version: str = Field(default="", max_length=64)
    provider_version: str = Field(default="", max_length=64)
    openai_version: str = Field(default="", max_length=64)
    activity_days: int | None = Field(default=None, ge=1, le=36500)
    activity_address_days: int | None = Field(default=None, ge=1, le=36500)
    draw_provider_version: str = Field(default="", max_length=64)
    apple_client_id: str | None = None
    apple_client_secret: SecretStr | None = Field(default=None, repr=False)
    terms_version: str = Field(default="", max_length=64)
    privacy_version: str = Field(default="", max_length=64)
    request_retention_days: int | None = Field(default=None, ge=1, le=3650)

    @property
    def rights(self) -> bool:
        return self.organizations and self.data_export

    billing: Literal["off", "test", "live"] = "off"
    billing_live: bool = False
    billing_plans: dict[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")], BillingPlan] = (
        Field(default_factory=dict)
    )
    billing_return_url: str | None = Field(
        default=None, pattern=r"^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?$"
    )
    stripe_secret_key: SecretStr | None = Field(default=None, repr=False)
    stripe_webhook_secret: SecretStr | None = Field(default=None, repr=False)

    @field_validator("billing_live", "billing_return_url", "billing_plans", mode="before")
    @classmethod
    def billing_options(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, str):
            if not value.strip():
                return {"billing_live": False, "billing_plans": {}}.get(info.field_name or "")
            if info.field_name == "billing_plans":
                return json.loads(value)
        return value

    @field_validator("stripe_secret_key", "stripe_webhook_secret", mode="before")
    @classmethod
    def billing_secret(cls, value: object, info: ValidationInfo) -> object:
        if info.data.get("billing") == "off" or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @model_validator(mode="after")
    def validate_billing(self) -> Settings:
        if self.billing != "off" and not self.organizations:
            raise ValueError("Billing requires organizations")
        if self.billing == "live" and not self.billing_live:
            raise ValueError("Live billing requires BILLING_LIVE")
        if self.stripe_secret_key is not None:
            key = self.stripe_secret_key.get_secret_value()
            if not key.startswith((f"sk_{self.billing}_", f"rk_{self.billing}_")):
                raise ValueError("Stripe key does not match billing mode")
            if not self.stripe_webhook_secret or not self.billing_return_url:
                raise ValueError("Configure webhook verification and a return URL")
        prices = [v.offer.price_id for v in self.billing_plans.values() if v.offer]
        if len(set(prices)) != len(prices):
            raise ValueError("Each price must identify exactly one plan")
        return self

    staff_login: bool = False
    sso: bool = False
    scim: bool = False
    legal_live: bool = False

    #: Customer sign-in: the Neon Auth (Managed Better Auth) base URL, e.g.
    #: https://ep-x.neonauth.us-east-2.aws.neon.tech/neondb/auth. Unset: no customer can
    #: sign in, and every request acts as today's founder credentials do.
    customer_auth_base_url: str | None = None
    #: Override the JWT issuer / audience. Neon Auth sets both to the base URL's origin.
    customer_auth_issuer: str | None = None
    customer_auth_audience: str | None = None
    #: The age a customer confirms at sign-up before reaching anything but /me.
    customer_min_age: int = Field(default=18, ge=13, le=21)
    #: Sign-up is open, so these brakes bound what strangers can cost (services/usage.py).
    #: New accounts a day across the whole service, then sign-up pauses until tomorrow.
    customer_new_accounts_per_day: int = Field(default=200, ge=0)
    #: Per customer, per rolling 24 h: builds and "Make it better" runs (GPU), and scans.
    customer_daily_builds: int = Field(default=10, ge=0)
    customer_daily_scans: int = Field(default=20, ge=0)
    #: Live places one customer may keep.
    customer_max_places: int = Field(default=25, ge=0)
    #: sha256(issuer NUL subject) of the founder's own sign-in: it becomes the founder
    #: account, which owns everything made before sign-in (models/account.py).
    #: Verified sign-in emails that ARE the founder account (comma separated; a secret, the
    #: repo is public). Lets the owner in on the first sign-in, before a principal id exists.
    founder_emails: str | None = Field(default=None, repr=False)
    #: How far signed-out reads are closed (app/api/gate.py; docs/SCAN_LOCKDOWN.md).
    #: off: the founder's places read as before sign-in existed. compat: every list is
    #: closed, and only COMPAT_READS (one capture or site by its exact id) stay open for app
    #: builds that send no key. full: health and sign-in only. Customers' rows are closed
    #: to everybody else in all three.
    scan_lockdown: Literal["off", "compat", "full"] = "full"
    founder_principal_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_land_identity(self) -> Settings:
        if self.rights and self.customer_min_age < 18:
            raise ValueError("Minimum age is 18")
        if self.land_auth_mode == "oidc":
            if (
                not self.land_oidc_audience
                or not self.land_oidc_issuer
                or not self.land_oidc_jwks_url
            ):
                raise ValueError("OIDC land access requires issuer, audience and JWKS URL")
            if not self.land_oidc_issuer.startswith(
                "https://"
            ) or not self.land_oidc_jwks_url.startswith("https://"):
                raise ValueError("OIDC issuer and JWKS URL must use HTTPS")
        return self

    # Signing key for the phone-handoff tokens (app/services/handoff.py). Unset falls back
    # to deriving one from `api_write_token`, and failing that to a random per-process key
    # -- see `handoff.key_for`. Set it explicitly when the API runs as more than one
    # process, or a token minted by one will be refused by the next.
    api_handoff_secret: str | None = None
    # The phone key (app/services/phone_key.py): a short shared key typed once on a phone,
    # stored only as comma-separated `pbkdf2_sha256$<iterations>$<salt hex>$<digest hex>`
    # hashes. Unset means phone access is closed. Keys share the phone-created scope:
    # captures, bundle uploads/processing, questions and scoped property reads.
    api_phone_key_hash: str | None = None
    # The iPhone app's key hash, kept apart so a workflow can set it from the PHONE_API_TOKEN
    # Actions secret without reading or overwriting API_PHONE_KEY_HASH (Fly cannot read a
    # secret back). Same format and scope; either setting's keys are accepted.
    api_phone_app_key_hash: str | None = None
    # How many captures the phone key may create in any 24 hours.
    api_phone_daily_captures: int = 20
    # Uploading stores bytes; paid cloud work requires an explicit process request.
    phone_upload_auto_process: bool = False
    # The request header holding the real client address, for the per-client rate limits
    # (app/services/ratelimit.py). Fly's proxy sets `Fly-Client-IP` on every request, so
    # behind Fly it cannot be forged; without it every client shares the proxy's address.
    # The default is believed only on Fly (FLY_APP_NAME set); elsewhere anyone could send
    # it, and the socket's peer is used. Name another proxy's header to believe that one,
    # or set it empty to always use the socket's peer. An IPv6 client is its /64.
    api_client_ip_header: str = "Fly-Client-IP"
    # The secret (32 characters or more) shared with the site's own function, when that
    # function passes browser requests on: with it the per-client limits count the visitor
    # the function names, not the function. Unset, a request naming a visitor is not believed.
    api_site_proxy_secret: str | None = None

    # Search by meaning (app/services/text_encoder.py): the directory
    # tools/captures/export_text_encoder.py wrote -- SigLIP 2's text tower, which the image
    # bakes in at /opt/text-encoder and points TEXT_ENCODER_DIR at. It is used only when
    # TEXT_ENCODER_ENABLED is true: loaded, the encoder takes the API process from ~360 MB to
    # ~880 MB resident and peaks at ~1.03 GB while it loads (measured 2026-10-19), more than
    # a 1 GB app machine has, so it is off unless a deployment turns it on (docs/DEPLOYMENT.md,
    # "Search by meaning runs on the app machine": that needs a 2 GB app machine). Off, or with
    # no directory, `GET /api/v1/text-embeddings` answers 503 and the viewer searches by tags
    # alone. Threads: onnxruntime's intra-op count; the app machine is shared-cpu-2x.
    text_encoder_enabled: bool = False
    text_encoder_dir: Path | None = None
    text_encoder_threads: int = 1

    cesium_ion_server_token: str | None = None
    cesium_ion_api_base: str = "https://api.cesium.com"

    # Mission planning agent. With a key the plan drafter calls Claude through the official
    # SDK; without one it falls back to a rule-based drafter and says so in every draft.
    ask_model: str = "claude-opus-5-6"
    ask_analysis_app: str = "hex-analysis"
    ask_analysis_enabled: bool = False
    ask_reasoner: Literal["claude", "mock"] = "claude"
    ask_mode: Literal["live", "replay"] = "live"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-6"

    # Local 3D Tiles served by the API at /api/v1/tiles. **Development only.** The
    # container image built from infra/api.Dockerfile copies apps/api/ and the two
    # tools/ projects the worker runs, and no data/ at all, so this directory does not
    # exist there and the mount is simply absent -- which is why a deployment's tiles come
    # out of object storage (see `tiles_base_url`) and not from here. Relative paths are
    # from the repo root.
    tiles_dir: str = "data/tiles"
    # Where a capture's published tiles are served from, as a URL prefix that a slug is
    # appended to: `<tiles_base_url>/<slug>/splat/tileset.json`.
    #
    # Unset, it is derived by app/seed/captures.py::tiles_base_url, whose rule is: **a
    # capture is served from the checkout when the checkout has it, and from the bucket
    # otherwise.** Production never reads the checkout; it does not have one. Set this to
    # put a CDN in front of the bucket -- R2's custom domain, which is not the S3 API domain
    # that presigning uses (OBJECT_STORAGE_PUBLIC_URL).
    tiles_base_url: str | None = None
    # The URL the browser reaches the API at, for seeding absolute tileset URLs.
    public_api_base: str = "http://localhost:8000"
    # The origin the *web app* is served from, for the phone-handoff URL a QR code encodes.
    # localhost is right for development and useless to a real phone, which is the point at
    # which a deployment has to set this.
    public_web_base: str = "http://localhost:5173"

    # --- The worker (app/worker) ----------------------------------------------------
    # Where a run's workdir lives. It survives the run: "retry from this stage" reads the
    # outputs of the stages that already succeeded out of it, and A6's `checkpoint/`
    # contract is only worth anything while the directory is still there.
    worker_workdir: str = "var/worker"
    # "stub", "local" or "cloud". "local" since A8: Lane 1's stages are real, so a
    # dropped `.ply` or `.spz` becomes a site with no human step, and a worker that ran
    # the stub by default would produce sites pointing at fabricated tilesets. "cloud"
    # (B1b) adds a GPU runner for the stages that declare `gpu:`, so Lane 2's `train`
    # has somewhere to go; with it unset `photo-reconstruct` still fails at `train` with
    # a message naming the tier it wanted, which stays the honest default.
    worker_runner: str = "local"
    # Where a GPU stage is dispatched, preferred first. Comma-separated, and the **last
    # one is the fallback**: a stage that keeps being preempted is moved down the list
    # rather than retried on the cheap host until the cheap host has cost more. The last
    # entry must not be interruptible, which `Placement.of` enforces at startup.
    # Known names: fake (tests), subprocess (a box you have a shell on), modal (a sketch
    # that has never run -- see tools/pipeline/modal_adapter.py).
    worker_cloud_providers: list[str] = Field(default_factory=list)
    # How many preemptions of one stage before it moves to the next provider.
    worker_preemptions_before_fallback: int = 2
    # The Modal app ModalAdapter looks `run_stage_<tier>` up in: the name infra/modal/app.py
    # deploys under. It defaulted to empty and the adapter then fell back to "twin", which
    # is not the app's name, so the first GPU dispatch would have failed on a lookup.
    worker_modal_app: str = "twin-pipeline"
    # How often a dispatched stage is polled, and how often the machine running it is
    # asked to sync `checkpoint/` back. The second is the one that decides how much work
    # a preemption throws away.
    worker_cloud_poll_s: float = 5.0
    worker_checkpoint_every_s: float = 60.0
    # A directory both the worker and the machine running a dispatched stage can see --
    # an NFS mount, or a workstation whose GPU is in the same box. Unset, a dispatched
    # stage's inputs, checkpoint and outputs move through the bucket.
    worker_cloud_transfer_dir: str | None = None
    # Extra recipes, by name, for tests and for a deployment that ships its own. The
    # pipeline's shipped recipes are found without this.
    worker_recipe_dir: str | None = None
    # Modules the recipe process imports before planning, so their `@stage_impl`s are
    # registered. Comma-separated, like API_CORS_ORIGINS. A deployment that carries its
    # own stages names them here rather than editing the pipeline.
    worker_impl_modules: list[str] = Field(default_factory=list)
    # A0 #2: the claim commits immediately and holds a lease; a worker pushes the expiry
    # forward while it supervises the run. 30 s against a 2 s heartbeat tolerates fourteen
    # missed beats before another worker may take the job.
    worker_lease_s: float = 30.0
    # How often the supervisor beats: it renews the lease, notices a cancellation and
    # drains the running recipe's progress on the same tick. Also the worst-case latency
    # of `POST /jobs/{id}/cancel`.
    worker_poll_s: float = 2.0
    # How long to wait before asking for work again when the queue was empty.
    worker_idle_s: float = 2.0
    # Attempts per stage before the job is dead-lettered. Counts crashes and reclaims as
    # well as ordinary failures, because a job that kills its worker would otherwise be
    # picked up forever by whoever is next.
    worker_max_attempts: int = 3
    # Attempts a stage gets on top of `worker_max_attempts` for having been preempted.
    # Being taken off a cheap interruptible box is not the stage failing, so it does not
    # spend the budget meant for one that is -- but the ceiling is still hard.
    worker_max_preemptions: int = 4
    # The most one job may be billed, across every stage and attempt, in dollars: no
    # remote call starts past it and a running one is cancelled when its cost would go
    # over it, and the job is dead-lettered saying so. A typical Lane 2 run is a dollar
    # or two (an L4 hour is ~$0.96 with its reservation); 20 is a runaway guard, not a
    # budget. 0 turns it off.
    worker_job_cost_cap_usd: float = 20.0
    # A remote call whose trainer stops printing progress is cancelled as timed out once
    # it has run this many times what its newest progress line projected (plus 30 min).
    # 0 turns it off; the provider's own limit (six hours on Modal) still applies.
    worker_deadline_factor: float = 2.0
    # A healthchecks.io-style URL pinged for active runs only: `<url>/start` when a job
    # is claimed and every minute while it runs, `<url>` when it succeeds, `<url>/fail`
    # when it fails. Nothing while idle, so the check wants a long period (30 days) and a
    # grace of a few minutes (5): app/worker/alerts.py. Unset, nothing is pinged.
    worker_heartbeat_url: str | None = None
    # Below this many GB free on the workdir's volume the worker does not claim, says so
    # in its log, and evicts finished runs' workdirs older than `worker_evict_after_days`
    # to make room. 0 turns the check off.
    worker_min_free_gb: float = 5.0
    # 2, not 7: a finished beach run keeps ~7.7 GB of outputs on the 20 GB volume, so a
    # week of them blocked the next full-data scan (2026-11-11). Retry-from-stage still
    # works for two days; after that a retry starts over from the upload.
    worker_evict_after_days: float = 2.0
    # Pause between attempts at the same stage.
    worker_retry_backoff_s: float = 2.0
    # Jobs one worker process supervises at once, each in its own slot with its own claim,
    # lease, heartbeat and recipe process (app/worker/loop.py). 1 until raised: the
    # worker's README gives the memory each slot costs on the 2 GB machine.
    worker_concurrency: int = Field(default=1, ge=1, le=8)
    # Slots on top of those that only claim a recipe with no `gpu:` stage -- today
    # `splat-ingest` -- so a one-minute ingest does not wait behind a two-hour training
    # run, and two training runs (two GPUs billed, two videos on the 20 GB volume) never
    # share the machine. The worker reads the recipes at start-up to know which qualify.
    worker_cpu_only_slots: int = Field(default=0, ge=0, le=4)
    # Slots on top of those that only claim the build of a scan (`photo-mesh`,
    # `browser-mesh`), so two scans made close together do not wait for each other. Such a
    # build runs on Modal and brings back a few hundred MB, unlike a training run.
    worker_scan_slots: int = Field(default=0, ge=0, le=4)
    # An idle worker polls every `worker_idle_s` for this long, then backs off -- doubling
    # a period at a time -- to `worker_idle_max_s`. A queue checked every 2 s forever is a
    # database that never scales to zero.
    worker_idle_backoff_after_s: float = 60.0
    worker_idle_max_s: float = 30.0
    # With nothing running and nothing claimed for this long, the worker exits 0 and its
    # machine stops (fly.toml restarts it only on failure); the API starts it again when
    # it queues a job (app/services/worker_wake.py). 0 polls forever -- which is what a
    # checkout wants, having nothing to start it again: .env.example sets 0.
    worker_idle_exit_s: float = Field(default=900.0, ge=0)

    # The same for the Land research worker (app/research/__main__.py): it backs off from
    # 2 s to 30 s, writes presence only during runs, and exits 0 after this long idle; the
    # API wakes the `research` process group when it queues research. 0 polls forever,
    # which a checkout wants for the same reason as above: .env.example sets 0.
    research_idle_exit_s: float = Field(default=300.0, ge=0)

    # --- Waking the worker (app/services/worker_wake.py) ----------------------------
    # A Fly token that may start this app's machines (`fly tokens create deploy`). Unset,
    # queueing a job wakes nothing, which is right for development: there is no machine.
    fly_api_token: str | None = None
    # Set by Fly on every machine; the app whose `worker` machines a new job starts.
    fly_app_name: str | None = None
    # A healthchecks.io-style check URL. Queueing a job onto an idle worker pings
    # `<url>/start` (not while one is running: the job waits for it); the worker pings
    # `<url>` when it claims one, so a job queued and never claimed raises an alert. A long
    # period (30 days), a grace longer than a cold start (10 min). A secret: logs redact it.
    queue_check_url: str | None = None

    # --- Where builds run (app/services/build_dispatch.py, infra/modal/builds.py) -----
    # `fly`: queueing a job starts the Fly worker machine, which runs builds one at a
    # time. `modal`: queueing a job spawns one Modal CPU container per job (many at once);
    # the Fly worker is not started. Research always stays on Fly.
    build_runner: Literal["fly", "modal"] = "fly"
    # The Modal app and function `modal` spawns (infra/modal/builds.py).
    build_modal_app: str = "twin-builds"
    build_modal_function: str = "run_build"
    # The Modal environment it is deployed in; None is the workspace's default. A test
    # copy uses its own (e.g. `staging`), never production's.
    build_modal_environment: str | None = None
    # Check new automatic re-alignment links against observed surface appearance.
    place_check: bool = True
    # Write finished models to object storage instead of their database row
    # (app/services/blob_store.py). Code older than migration 0059 cannot read such a
    # model, so turn it on only once a release that has it is staying.
    preview_offload: bool = False
    # A finished model kept in object storage (app/services/blob_store.py) is answered
    # with a 307 to a short-lived bucket link instead of being streamed through the API.
    # Off until the web viewer is checked against the bucket's CORS rule.
    preview_redirect: bool = False

    api_host: str = "0.0.0.0"  # noqa: S104 - container default, documented in DEPLOYMENT.md
    api_port: int = 8000

    # --- Observability (app/observability.py) ---------------------------------------
    # The level of the API's own `twin.*` loggers; libraries stay at WARNING.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    # `json` (one object per line) or `text`. Unset: json in production, text elsewhere.
    log_format: Literal["json", "text"] | None = None
    # Error reporting. Unset, sentry-sdk is never imported.
    sentry_dsn: str | None = None
    # The share of requests traced for performance. 0 sends errors only.
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)

    # --- Daily database copy (app/services/db_backup.py) ----------------------------
    # A bucket of its own, with a key that opens only that bucket: a bug or a stolen
    # app key that deletes customer files must not reach the copies too. Unset, the API
    # takes no copies (Neon's own restore window is then the only backup). The endpoint
    # and region default to OBJECT_STORAGE_*'s, which is the same R2 account.
    backup_bucket: str | None = None
    # Without a bucket of its own: put the copies in the app's private bucket, with the
    # app's key. Covers losing the database, not losing the storage key.
    backup_to_storage: bool = False
    backup_access_key: str | None = None
    backup_secret_key: str | None = None
    backup_endpoint_url: str | None = None
    # Hours between copies. The API checks the newest copy's age once an hour (a listing
    # in R2, so the database stays asleep) and takes one only when it is older than this.
    backup_every_h: float = Field(default=24.0, gt=0)
    # A healthchecks.io-style URL: `/start` when a copy begins, `<url>` when it is saved,
    # `/fail` when it is not. Period 1 day, grace 2 hours. A secret: logs redact it.
    backup_check_url: str | None = None

    @field_validator("log_level", "log_format", mode="before")
    @classmethod
    def _case_insensitive(cls, value: object, info: ValidationInfo) -> object:
        # `LOG_LEVEL=info` and `LOG_FORMAT=JSON` mean what they say; an empty value is unset.
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return "INFO" if info.field_name == "log_level" else None
            return value.upper() if info.field_name == "log_level" else value.lower()
        return value

    @field_validator(
        "api_cors_origins", "worker_impl_modules", "worker_cloud_providers", mode="before"
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        """Production, or the test copy: `staging` keeps every production guard (a write
        token, real storage, JSON logs), because a test copy that is laxer than what it
        tests passes changes that production then refuses. Sentry and the check URLs
        tell the two apart by `environment` itself."""
        return self.environment.lower() in {"production", "prod", "staging"}

    @property
    def is_staging(self) -> bool:
        return self.environment.lower() == "staging"

    @property
    def backup_target(self) -> str | None:
        """The bucket the daily database copy goes to; None takes no copies."""
        if self.backup_bucket_configured:
            return self.backup_bucket
        return self.object_storage_bucket if self.backup_to_storage else None

    @property
    def backup_bucket_configured(self) -> bool:
        return bool(
            self.backup_bucket
            and self.backup_access_key
            and self.backup_secret_key
            and (self.backup_endpoint_url or self.object_storage_endpoint_url)
        )

    @property
    def tiles_source_configured(self) -> bool:
        """Is there anywhere a browser could fetch a capture's tiles from?

        Either an explicit `TILES_BASE_URL` (a CDN, R2's custom domain) or a bucket whose
        public URL `app/seed/captures.tiles_base_url` can derive one from. With neither,
        that function falls back to this API's `/api/v1/tiles` static mount -- which
        production disables outright, and which the container image has no `data/tiles`
        to serve in any case, so every seeded tileset URL would 404.

        `create_app` refuses to start a production deployment in that state rather than
        logging it, for the same reason it refuses one with no write token: a
        misconfiguration that only shows up as a broken globe in someone's browser is
        worse than one that shows up as a deploy that would not go out.
        """
        return bool(self.tiles_base_url) or self.object_storage_configured

    @property
    def publish_bucket_configured(self) -> bool:
        """True where published tiles go somewhere other than the upload bucket."""
        return bool(
            self.object_storage_public_bucket
            and self.object_storage_public_bucket != self.object_storage_bucket
        )

    @property
    def object_storage_configured(self) -> bool:
        return bool(
            self.object_storage_endpoint_url
            and self.object_storage_bucket
            and self.object_storage_access_key
            and self.object_storage_secret_key
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
