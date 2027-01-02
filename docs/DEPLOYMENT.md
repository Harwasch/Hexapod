# Deployment

**Production exists, deployed by the operator** (as of 2026-09-23): Pages, the Fly app
`twin-api` with its `worker` process and a 20 GB volume, Neon, and the two R2 buckets. The
Modal pair is a repository secret that `provision.yml` forwards to Fly. That is the
operator's report; nothing in this repository has observed it, and this document was
first written before any of it existed. What it describes is what the repository
_codifies_ — every row of the table below has a file behind it — plus, at the end, a
[handover](#handover): create accounts, mint tokens, paste secrets, dispatch. Everything
after a token exists is `.github/workflows/provision.yml`. **The GPU half of Lane 2 first
ran on 2026-10-22**: a Modal smoke, then two real iPhone captures in production;
[GPU training — Modal](#gpu-training--modal) has what each one measured and cost. Read
[what is unverified](#what-is-unverified) before trusting any provider-specific claim in
here.

| Layer                           | Where                        | Codified in                                            |
| ------------------------------- | ---------------------------- | ------------------------------------------------------ |
| Web bundle                      | Cloudflare Pages             | `wrangler.toml`, `infra/pages/_headers`                |
| API (`app` process)             | Fly.io                       | `fly.toml`                                             |
| Worker (`worker` process)       | Fly.io, same image           | `fly.toml` (`[processes]`, `[[mounts]]`)               |
| Captures, tiles, `catalog.json` | Cloudflare R2                | `infra/cors/production.json`, `infra/cors/apply-r2.sh` |
| Lane 2 remote stages            | Modal: `cpu4`, L4 up to L40S | `infra/modal/app.py`, `.github/workflows/modal.yml`    |
| Database                        | Neon (Postgres 16 + PostGIS) | `.github/workflows/provision.yml`                      |
| Provisioning                    | GitHub Actions, on demand    | `.github/workflows/provision.yml`                      |
| Deploys                         | GitHub Actions, on demand    | `.github/workflows/deploy.yml`                         |

Why Fly for the compute and Cloudflare for the edge, when consolidating on one provider was
on the table: [ADR 0007](DECISIONS/0007-fly-for-the-api-cloudflare-for-the-edge.md). The
short version is the worker: it is a poll loop that supervises hours-long runs and renews a
lease every two seconds, and a sleep-on-idle runtime has nowhere to put that. (It does stop
when there is nothing to do — on its own terms, never mid-run; see
[waking the worker](#waking-the-worker-and-letting-neon-sleep).)

The frontend never serves large 3D assets. The browser streams them from Cesium ion or from
R2, and uploads go browser → R2 directly over presigned URLs. The API carries metadata.

## One image, two commands

`infra/api.Dockerfile` builds a single image. Its `CMD` runs `alembic upgrade head` and then
uvicorn; `python -m app.worker` is the same image run as the worker. On Fly the two
`[processes]` entries replace `CMD`, and migrations move to `[deploy] release_command` so
that they run once per deploy rather than once per machine boot.

```bash
docker build -f infra/api.Dockerfile -t twin-api .
docker run -p 8000:8000 --env-file .env twin-api              # the API
docker run --env-file .env twin-api python -m app.worker      # the worker
docker run --env-file .env twin-api python -m app.seed        # seed the catalogue, once
```

CI's `image` job builds this image (on a pull request that touches what goes into it) and asserts against the running container
that the API is healthy, that `/api/v1/recipes` lists both recipes, that the pipeline's
stages import in the image's venv, that `python -m app.worker --once` exits cleanly, that
every command `fly.toml` names exists on `PATH` in the image, and that a production
configuration both starts when it is complete and refuses to start when it is not.

## Web — Cloudflare Pages

```bash
pnpm install --frozen-lockfile
pnpm --filter @twin/web build            # -> apps/web/dist
cp infra/pages/_headers apps/web/dist/   # Pages reads this from the deployed root
pnpm dlx wrangler pages deploy           # project and directory come from wrangler.toml
```

`.github/workflows/deploy.yml` runs those four commands, for one of two websites
(`apps/web/src/sites.ts`, `WEB_SITE` at build time; unset builds every page together):

| Site    | Address                                | `deploy.yml` target | Pages                                                                   |
| ------- | -------------------------------------- | ------------------- | ----------------------------------------------------------------------- |
| `app`   | `https://twin-web-f57.pages.dev`       | `web`, `everything` | places (also the root), camera, report, legal pages, `globe-embed.html` |
| `globe` | `https://globe.twin-web-f57.pages.dev` | `globe`             | the earlier globe (root), scans, upload, data console, Worlds, landing  |

Nothing in the app links to the globe site; each site redirects the other's old addresses, and
a browser keeps the part after `#`. The globe site changes only when `globe` is dispatched. It
calls the same API (`GLOBE_SITE_ORIGIN` in `fly.toml`) and buckets (that target adds it to
their CORS rules; `provision.yml` replaces those rules, so dispatch `globe` again after it).
The write token is kept per address, so it is entered once on each. `globe-embed.html` stays
with the app because installed iPhone builds load it from there and refuse any other origin.

The public home page (`apps/home`) is a third site, `https://home.twin-web-f57.pages.dev`, on the
Pages branch `home`. Only target `home` deploys it. It sends scan requests and their
videos to the same API from the visitor's browser (`HOME_SITE_ORIGIN` in `fly.toml`; deploy an API that
has it first). Its one function, `/deposit`, takes the refundable drone deposit through Stripe once `STRIPE_PUBLISHABLE_KEY` and
`STRIPE_SECRET_KEY` are set; the amount is in `apps/home/functions/price.js`. It says `noindex` in two
places (`apps/home/index.html`, `infra/home/_headers`); take both out when it is promoted.

A preview of the app can go to `https://new-design.twin-web-f57.pages.dev` (Pages branch `new-design`) with
target `new-design`, dispatched on the branch to try. It never touches the live site, but it uses the live
API and real places. The API needs `DESIGN_SITE_ORIGIN` (`fly.toml`) first, and Neon Auth needs the address
among its trusted domains. How to take it all back is noted at the `web` job in `deploy.yml`.

To be told of each new scan request, save a Slack incoming webhook or a private `https://ntfy.sh/<topic>`
address as the repository secret `SCAN_REQUEST_ALERT_URL` and deploy `api`. The message says only that a
request came in.

It is a **Direct Upload** Pages project, not a Git-integrated one: the build happens in the
workflow, where the `VITE_*` values live as repository secrets and variables. There is
therefore nothing to connect and no build command to configure, which is why
`provision.yml` can create the project with one API call.

The bundle is **three HTML entry points**, not a single-page app — `index.html` (the globe),
`upload.html` (what a phone opens after scanning the handoff QR: no CesiumJS), and
`admin.html` (the data console). So there is no SPA fallback: Pages serves each document, and
`_redirects` (written by the site's build) names only the pages that live on the other site. The handoff URL the API mints is
`<PUBLIC_WEB_BASE>/upload.html#<token>` — a literal path, which must keep working.

Only `index.html` may load CesiumJS. `node apps/web/scripts/check-bundle.mjs [dist]` reads a
build the way a browser would (entry scripts, modulepreloads, stylesheets, then every static
import) and exits non-zero if `admin.html`, `upload.html` or `view.html` reaches a Cesium
chunk; it also prints what each page loads, raw and gzipped. e2e cannot see this — the dev
server does no chunking — and it is exactly what broke once: a shared `tslib` bundled inside
`cesium-*.js` made the console modulepreload the whole engine (`vite.config.ts` says how).

Build-time environment, all public once the bundle ships:

| Variable                       | Production value                                                                    |
| ------------------------------ | ----------------------------------------------------------------------------------- |
| `VITE_CESIUM_ION_ACCESS_TOKEN` | your token, scopes `assets:read` + `geocode`, Allowed URLs = your Pages origin      |
| `VITE_API_BASE_URL`            | `https://twin-api.fly.dev` (absolute; the dev proxy is dev-only)                    |
| `VITE_ENABLE_PHOTOREALISTIC`   | on by default; `false` unless your token has Google access and you accept the terms |
| `VITE_ENABLE_DEV_TOOLS`        | leave unset/false                                                                   |
| `VITE_DEFAULT_*_ASSET_ID`      | optional                                                                            |
| `VITE_OFFLINE_CATALOG_URL`     | `https://tiles.example.com/catalog.json` — the offline catalog, see below           |

`infra/pages/_headers` sets caching and a few conservative security headers. Two notes worth
keeping: there is no `Content-Security-Policy`, because CesiumJS spawns workers and
instantiates WebAssembly and a policy written without a browser to test it against breaks
the globe on first load; and `/cesium/*` is `immutable` only because `vite.config.ts` copies
Cesium's static directories (which are not content-hashed) under a path named for the
installed version, `/cesium/<version>/`, so upgrading the dependency changes the URLs rather
than the contents behind them. A patch to the `cesium` package's `Build/` would have to change
that name too; the engine patch does not touch it. `/fonts/*` (self-hosted, licences beside
them) is immutable on the same terms: a new cut of a font gets a new file name.

### The `/r2/` tile proxy, and the one host it serves

`functions/r2/[[path]].js` is a Pages Function that serves the public bucket's `r2.dev`
URL from the web app's own origin, over HTTP/2-3 and with cache lifetimes (r2.dev gives
HTTP/1.1 and neither). `HEAD /r2/` answers `X-Tile-Proxy: <the pinned host>`, and the web
app (`apps/web/src/lib/tileProxy.ts`) sends a URL through it only when the URL is on that
host. Any other `r2.dev` bucket — a tileset added through Add data, a demo or seed bucket —
loads from its own URL, as it would with no proxy. (The probe used to answer `1`, and every
`pub-*.r2.dev` URL was rewritten to a function that 404s all but one host.)

Whatever it answers is served from the origin where the console keeps the write token in
`localStorage`, so it is locked to exactly what it is for:

- **One host.** `TILE_PROXY_HOST`, in `wrangler.toml`'s `[vars]`, names the public bucket's
  `pub-<32 hex>.r2.dev` hostname. It is committed empty; `deploy.yml` writes it in before
  `wrangler pages deploy`, from the `public_bucket_url` input `provision.yml` passes, else
  the `R2_PUBLIC_URL` variable, else the host of the offline catalog URL. Any other host
  is a 404 that is never fetched. (It used to fetch _any_ `pub-*.r2.dev` host — every public
  R2 bucket in the world.)
- **Our Content-Type, by extension.** `.json`, `.glb`, `.b3dm`, `.pnts`, `.bin`, `.emb`,
  `.f32`, `.u8`, `.ply`, `.spz`, `.webp`, `.jpg`/`.jpeg`, `.png` — what the bucket actually
  holds. Anything else, including `.html` and `.svg`, is a 404. The upstream's own
  Content-Type is never passed through.
- **`X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox; default-src
'none'`** on every proxied response, so a mislabelled object opened as a page can run
  nothing.

**Unset is off, not open.** With no `TILE_PROXY_HOST` — a custom domain on the public
bucket, a dispatch that could not work the host out, a `wrangler pages deploy` run by hand —
the probe answers 404 without the header, every proxied path is a 404, and the web app
loads tiles from the bucket's own URL. A custom domain needs no proxy: Cloudflare already
serves it over HTTP/2 with caching, and the web app only ever routes `r2.dev` hosts here.
Tiles published under a _previous_ r2.dev host (an older public bucket) are not served
through the proxy: the web app loads them from that host directly, over HTTP/1.1 and
uncached, until they are republished into the current bucket.

## API and worker — Fly.io

```bash
fly apps create twin-api
fly volumes create twin_worker_data --size 50 --region iad --app twin-api
fly deploy --remote-only        # from the repository root: the build context is the repo
```

Those are the commands; `provision.yml` runs them for you, and the volume before the deploy
is not an ordering preference — the `worker` process group will not start without its mount.

The build context has to be the repository root — `infra/api.Dockerfile` copies
`tools/pipeline` and `tools/captures` as well as `apps/api`, and the worker cannot start
without them.

`fly.toml` declares:

- **three process groups from one image.** `app` runs uvicorn behind Fly's proxy and TLS;
  `worker` runs `python -m app.worker` and `research` runs `python -m app.research`,
  both without a proxy service.
- **`auto_stop_machines = "off"`, `min_machines_running = 1`** on the `app` group.
  One shared-cpu API machine stays running for iPhone uploads and the Worlds lease
  reaper. Worker and research groups still stop themselves when idle. See
  [keeping the API awake](#keeping-the-api-awake).
- **the worker stops itself when idle.** `WORKER_IDLE_EXIT_S=300`: with nothing running
  or queued for five minutes it exits 0 and its machine stays stopped; queueing a job starts
  it again. See [waking the worker](#waking-the-worker-and-letting-neon-sleep).
- **three worker slots**: `WORKER_SCAN_SLOTS=1`, which claims only the build of a scan, so two
  scans are built side by side; the `WORKER_CONCURRENCY=1` general slot; and `WORKER_CPU_ONLY_SLOTS=1`,
  which claims only recipes with no `gpu:` stage, so a one-minute `splat-ingest` is not
  queued behind a two-hour training run and two training runs never share the machine.
- **a liveness check** on `GET /healthz`, returning status and API version
  without opening a database session. `/api/v1/health` keeps its PostGIS check for
  humans and `deploy.yml`.
- **`kill_signal = "SIGTERM"`, `kill_timeout = "30s"`.** The worker treats SIGTERM as a stop
  flag: on its next tick it stops the recipe process, clears the lease on the job it holds
  and exits, so the next worker can take that job immediately instead of waiting the lease
  out. 30 s is fourteen ticks of headroom. A deploy does not stop a GPU call in flight: the
  recipe process is told it is a shutdown (SIGUSR1), leaves the Modal call running and
  writes down its id, and the next worker re-attaches to it at the same attempt
  (`apps/api/app/worker/README.md`, "A GPU call outlives the process that made it"). A
  cancelled job's call is cancelled within seconds. (Both keys are at the _top_ of
  `fly.toml`, before any table header. TOML gives a bare key to whichever table precedes
  it, so written next to the health check — where they read most naturally — they
  silently become fields of that check and Fly never sees them. CI asserts they are
  top-level.)
- **`[[restart]]` for the worker, `on-failure`.** A worker that crashes is restarted (ten
  tries); one that exits 0 on purpose is left stopped.
- **a 20 GB volume** at `/data`, on the `worker` group only, with
  `WORKER_WORKDIR=/data/worker`. See [the workdir](#the-workers-workdir). It asked for
  50 GB until the first real provisioning run met Fly's "To create more than 20GB in
  volumes please add a payment method"; `fly volumes extend` raises it later without a
  redeploy.

### Configuration

`fly.toml`'s `[env]` carries only what is true of any account: `APP_ENV=production`,
`ALLOW_PRIVATE_URLS=false`, `API_PORT`, `OBJECT_STORAGE_REGION=auto`, `WORKER_WORKDIR`.
Everything account-specific — including things that are not strictly secret, like your own
domain names — goes through `fly secrets set`, so nothing about your deployment is
committed.

| Secret                                                    | Notes                                                                        |
| --------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `DATABASE_URL`                                            | `postgresql+psycopg://…` with PostGIS enabled                                |
| `API_WRITE_TOKEN`                                         | **required** for full operator access                                        |
| `AGENT_WRITE_TOKEN`                                       | optional, scoped to the HWGeekom modeling service                            |
| `API_HANDOFF_SECRET`                                      | signing key for phone-handoff tokens; set it explicitly once >1 process      |
| `API_CORS_ORIGINS`                                        | your Pages origin, exact scheme + host, comma-separated                      |
| `OBJECT_STORAGE_ENDPOINT_URL`                             | `https://<account-id>.r2.cloudflarestorage.com` (the S3 API domain)          |
| `OBJECT_STORAGE_BUCKET`                                   | the **private** bucket: uploads under `captures/`, run outputs under `runs/` |
| `OBJECT_STORAGE_PUBLIC_BUCKET`                            | **required in production**: the only bucket the world can read               |
| `OBJECT_STORAGE_ACCESS_KEY` / `OBJECT_STORAGE_SECRET_KEY` | the R2 API token's pair                                                      |
| `OBJECT_STORAGE_PUBLIC_URL`                               | the **public bucket's** base — its custom domain, not the S3 API domain      |
| `TILES_BASE_URL`                                          | optional: a CDN prefix in front of the published tiles                       |
| `PUBLIC_API_BASE`                                         | the API's own public origin, used when seeding absolute tileset URLs         |
| `PUBLIC_WEB_BASE`                                         | the web origin, for the handoff URL a QR code encodes                        |
| `CESIUM_ION_SERVER_TOKEN`                                 | optional; `assets:read` for job monitoring. Never a `VITE_` variable         |
| `ANTHROPIC_API_KEY`                                       | optional; without it the plan drafter is rule-based and says so              |
| `FLY_API_TOKEN`                                           | a token that can start this app's machines; see waking the worker, below     |
| `QUEUE_CHECK_URL`                                         | optional; a healthchecks.io-style check for jobs queued and never claimed    |
| `SENTRY_DSN`                                              | optional; error reporting, see [Observability](#observability)               |
| `TEXT_ENCODER_ENABLED`                                    | optional, default false; `true` turns on search by meaning: needs 2 GB       |

### Production refuses to start when it cannot do its job

The startup checks live in `app/main.py`.

1. **No `API_WRITE_TOKEN`.** An unset token means writes are open, which is how a fresh
   checkout runs. `APP_ENV=production` plus an empty token raises at startup rather than
   serving an internet-facing API whose writes are open.
2. **Nowhere to serve capture tiles from.** Production with neither `TILES_BASE_URL` nor
   object storage configured used to log an error and carry on, seeding every capture
   against the `/api/v1/tiles` static mount — which production disables and the image has no
   `data/tiles` to serve in any case. The result was a catalogue of URLs that 404 in
   somebody's browser hours later, with one log line as the only trace. It now raises:

   > `APP_ENV=production` needs somewhere to serve capture tiles from, and has neither: set
   > `OBJECT_STORAGE_ENDPOINT_URL`, `OBJECT_STORAGE_BUCKET`, `OBJECT_STORAGE_ACCESS_KEY` and
   > `OBJECT_STORAGE_SECRET_KEY` (uploads need them regardless), or set `TILES_BASE_URL` to
   > the public prefix the tiles are published under. With neither, every capture would be
   > seeded against the `/api/v1/tiles` static mount, which production disables and this
   > image does not carry — so every tileset URL would 404.

   A bucket alone is enough; `TILES_BASE_URL` is for putting a CDN in front of it, not a
   second requirement.

3. **One bucket in both roles.** Production with storage configured and no
   `OBJECT_STORAGE_PUBLIC_BUCKET` raises. This is the guard with the widest blast radius
   and the quietest failure: a deployment that gets it wrong works perfectly. See
   **Two buckets, one key scheme** below for why.

4. **Invalid modeling credential.** When configured, `AGENT_WRITE_TOKEN` must be
   at least 32 bytes in production. It must always differ from `API_WRITE_TOKEN`.

On Fly a failed guard means the machine exits, the health check never passes and
`fly deploy` rolls back with the old version still serving. The failure is at deploy time,
in your terminal, which is the whole point. Note that `python -m app.seed` and
`python -m app.worker` do **not** build the app and so do not run these guards — but they
share the configuration, so an API that starts is an API whose configuration the seeder will
also find.

### The worker's workdir

`WORKER_WORKDIR` defaults to `var/worker`, which resolves to `/app/var/worker` _inside the
container_: on the image's own writable layer, thrown away on every restart, and competing
with the image's layers for the root disk while a 12 GB capture is in flight.

That matters because the workdir **outlives the run on purpose**: "retry from this stage"
reads the outputs of the stages that already succeeded out of it, and A6's `checkpoint/`
contract is worth nothing once the directory is gone. `fly.toml` therefore mounts a 20 GB
volume at `/data` on the worker group and sets `WORKER_WORKDIR=/data/worker` — roughly one
and a half 12 GB captures in flight, which is a starting size rather than a judgement about
how much room the worker needs. Grow it with `fly volumes extend`.

**If your host cannot give the worker a volume**, the deployment still works and nothing is
corrupted — a worker that dies mid-run leaves a lease that lapses, and A7's reclaim hands
the job to the next worker, which starts the recipe over. What you lose is the work: every
completed stage is recomputed, and a Lane 2 run that was two hours into `train` pays those
two hours again. You also need a root disk big enough for the largest capture plus the
image. Size the machine accordingly and treat restarts as expensive.

### Search by meaning runs on the app machine

`GET /api/v1/text-embeddings` embeds a viewer's object-search query with SigLIP 2's text
tower (docs/SCENE_OBJECTS.md §3 step 4), on the app machine's own CPU with onnxruntime. The
image's `text-encoder` build stage exports the tower from the pinned model revision with
torch (which does not reach the runtime image) and fails the build if it disagrees with
transformers; the runtime gets ~545 MB at `/opt/text-encoder` and `TEXT_ENCODER_DIR` points
at it. No secret, no Modal: the model is public (Apache-2.0).

**It is off unless `TEXT_ENCODER_ENABLED=true`** (app/config.py; the image sets the
directory but not the flag). Off, the route answers 503 and the viewer searches by tags.
**Turning it on in production needs a 2 GB app machine**: `fly scale memory 2048
--process-group app` first, then set the flag (`fly secrets set TEXT_ENCODER_ENABLED=true`,
or `[env]` in `fly.toml`), then watch the first search.

- **Memory -- why it is off by default.** The model loads on the first search, not at boot.
  Measured locally on 2026-10-19 (today's main, one uvicorn process): 358 MB resident
  before, 877 MB after, and a peak of 1.03 GB while it loads. The app group is
  `shared-cpu-1x` with 1 GB (`fly.toml`), so on it the first search would likely get the
  machine OOM-killed. onnxruntime's `disable_prepacking` and arena options do not lower the
  peak (measured). Unverified on Fly: after enabling it on 2 GB, watch the app machine's
  memory in Fly's metrics on the first search. To turn it off again, set the flag false
  (not by unsetting `TEXT_ENCODER_DIR`: the image's `ENV` sets that). The worker and
  research groups run the same image but never load it.
- **Time.** The first search on a freshly started machine pays ~0.9-1.3 s to load, later ones
  ~100-140 ms on one core (`TEXT_ENCODER_THREADS`, default 1; slower on a shared vCPU).
  Responses are cacheable (the same text gives the same vector).
- **Without it** (the flag false, the default, or the files missing) the route answers 503 and
  the viewer searches by tags, which is also what it does while the encoder loads.
- **Build.** The export stage downloads torch (CPU) and the 1.5 GB model once per uncached
  build: a few minutes on the builder. CI's `image` job asks the built image for
  embeddings.

### Waking the worker, and letting Neon sleep

A worker that polls the queue every two seconds forever keeps two things awake that need
not be: its own machine, and Neon's compute, which scales to zero only after five minutes
with no queries. So the worker now stops when it has nothing to do, and the API starts it
when it queues something. Both the capture and Land research process groups exit after
five idle minutes in `fly.toml`. Research uses `RESEARCH_IDLE_EXIT_S` (default 300;
0 disables exit for local development). It polls every 2 s for the first minute,
then 4, 8 and 16 s a minute at a time, capped at 30 s. Completing a run resets its
idle timer. Presence check-ins run every 15 s only during active research, with one
final stopped record when the run ends; empty polls and idle exit write no presence.
The API's research status retains the latest active/stopped presence for diagnosis.

Research enqueue paths, including the Land overview and the demo seed, wake the
`research` process group after the run is committed. HTTP routes do this in a background
task after the response; the command-line seed wakes synchronously. An idempotent retry
of a still-queued request also retries the wake. Both groups use the same bounded
Machines API calls and 20 s recheck; only capture jobs use `QUEUE_CHECK_URL`, since
research does not acknowledge that check. Without `FLY_API_TOKEN` and `FLY_APP_NAME`,
automatic wake is unavailable: start `pnpm dev:research` locally or set
`RESEARCH_IDLE_EXIT_S=0` to keep it running.

**Expected quiet period:** with no active jobs or other database clients, allow about
10 minutes from the last job finishing: five minutes until both worker groups stop
(the capture loop can overshoot by one 30 s poll), then Neon's configured idle delay
(five minutes for this deployment). Fly probes `/healthz` every 15 s and
no longer extend that delay. The web health hook polls the database-backed endpoint
every 60 s while its tab is visible, so a visible Hexapod tab keeps Neon awake. A hidden
tab never polled (TanStack Query's default, which `useHealth` now states explicitly), so
this change saves nothing there. Other open-page queries, external monitors, SQL editors
and deploy checks can still keep the database awake.

**Verify in the Neon console after deployment:** close Hexapod tabs and SQL editors,
wait for both workers to exit, then check that the compute endpoint becomes **Idle**
after its configured scale-to-zero delay. Inspect compute active time / CU-hours in
usage metrics over the following quiet hour; it should stop accumulating while idle.
Check the configured suspend delay and the $10 monthly budget's usage/alerts. Submit a
research request and confirm the endpoint becomes active, the request leaves the queue,
and the research machine stops again after completion plus five minutes. Repeat with a
capture job. These are acceptance checks, not production observations from this change.

Phone uploads store their archive without starting paid GPU work. `PHONE_UPLOAD_AUTO_PROCESS`
defaults to `false` and is explicitly false in production's `fly.toml`. The existing capture
status `not-started`, with completed files and no job, means **Stored**; no database migration
or new wire status is needed. The native app and phone upload page no longer call a process
endpoint automatically. **Refine in cloud** explicitly calls `POST /captures/{id}/process-bundle`
for native archives or `/phone/captures/{id}/process` for web uploads. New initial jobs use
`uuid5(capture_id, recipe)`; repeated requests recover the same job, including older random
IDs. Existing queued/running jobs continue normally. The preview `/refine` action also returns
its existing job while running, rather than creating another run.

The legacy `PHONE_UPLOAD_AUTO_PROCESS` override is ignored. Scene Build records an explicit
choice and waits for the complete archive before queuing High or Max. Phone-key requests to
`/captures/{id}/process-bundle` and `/phone/captures/{id}/process` must send
`X-Hex-Refine: 1` regardless of that setting. Missing or invalid headers receive 409,
"Update the app to refine in the cloud", without creating a job. This blocks older
clients' automatic process calls. Write-token/admin requests keep their existing behavior;
`POST /captures/{id}/process` creates a new run with the operator's options. Explicit phone
Refine retries failed or cancelled jobs in place and recovers running or complete jobs.
The iOS confirmation's display estimate has one source,
`CaptureStatus.cloudRefineEstimatedCost` in `apps/ios/App/Support/CaptureStatus.swift`.
It is an estimate per scan, not a billing quote. Upload completion is persisted separately
from the job ID, so stored uploads remain stored across app relaunches.

**The worker side** (`app/worker/loop.py`):

| Setting                       | `fly.toml` | Default | What it does                                                          |
| ----------------------------- | ---------- | ------- | --------------------------------------------------------------------- |
| `WORKER_IDLE_S`               | —          | 2       | how often an empty queue is polled at first                           |
| `WORKER_IDLE_BACKOFF_AFTER_S` | —          | 60      | then doubling once a period: 4, 8, 16 s a minute at a time…           |
| `WORKER_IDLE_MAX_S`           | 4          | 30      | …up to this                                                           |
| `WORKER_IDLE_EXIT_S`          | 300        | 900     | exit 0 after this long with nothing running or claimed; 0 never exits |

The exit is only ever between jobs — a slot holding a job counts as busy, and the clock
restarts when a job ends — so nothing about leases or SIGTERM changes. An exit status of 0
leaves the machine **stopped**: `fly.toml`'s `[[restart]]` policy for the group is
`on-failure`, so Fly restarts a worker that crashed and leaves one that finished alone.
The volume and the workdir stay as they are. `.env.example` sets `WORKER_IDLE_EXIT_S=0`,
because a checkout has nothing that would start the worker again.

**The API side** (`app/services/worker_wake.py`). Every route that queues a job —
`POST /captures/{id}/process`, the phone's process and refine, `POST /jobs/{id}/retry` —
adds a background task that runs after the commit and after the response has been sent.
It lists the app's machines through Fly's Machines API
(`https://api.machines.dev/v1/apps/$FLY_APP_NAME/machines`; Fly sets `FLY_APP_NAME` on
every machine), and starts each one whose `config.metadata.fly_process_group` is `worker`
and whose state is `stopped` or `suspended`. Every request has a 5 s timeout, a failure is
a warning in the log and never an error to the caller, and with no `FLY_API_TOKEN` the
whole thing is a no-op — which is what development gets.

A **cancel** of a job a worker had claimed (`POST /jobs/{id}/cancel`, the phone's stop)
wakes the worker the same way, without the queue check's `/start`: a worker that was not
there to see the cancel — crashed, out of restarts, or stopped with `fly machine stop` —
may have left a GPU call running, and the worker cancels the calls of every job that is
over when it starts (`app/worker/reaper.py`), and every five minutes after.

**The race** is a job committed just as the worker decides to exit. The worker asks the
queue once more, under the lock every claim takes, immediately before exiting; a job that
lands after that question finds the machine still `started`, which a start request does not
change. So when the wake call finds a worker machine already up, it looks again 20 s later
and starts any that have stopped by then. A worker that took the job cannot be among them:
it would not exit for another five minutes with the deployed settings.

**`FLY_API_TOKEN`** is a Fly **secret on the app** (`fly secrets set`), read by the `app`
machines — not the GitHub secret of the same name, which is org-scoped so that
provisioning can create the app. Mint the narrowest token that can start machines:

```bash
fly tokens create deploy -a twin-api     # app-scoped; can start (and deploy) this app's machines
fly secrets set -a twin-api FLY_API_TOKEN='FlyV1 fm2_…'
```

The value is used as Fly prints it (`FlyV1 …`); an older personal token without that prefix
is sent as a bearer token. A deploy token can do more than start machines — it can deploy
the app — and Fly's macaroon tokens can be attenuated further; a narrower token that still
reaches `/machines/{id}/start` has not been tried here. `provision.yml` does not set this
secret yet. Without it, a worker that has exited stays stopped until a person runs
`fly machine start` — so either set it or set `WORKER_IDLE_EXIT_S = "0"` in `fly.toml`.

**`QUEUE_CHECK_URL`** (optional) is a [healthchecks.io](https://healthchecks.io)-style check
URL. Queueing a job onto an idle worker pings `<url>/start`; the worker pings `<url>`
whenever it claims a job. Set the check's **period long (30 days)** — it hears nothing
while nobody queues anything — and its **grace longer than a cold start (10 minutes)**, and
a job that is queued and never claimed — an expired token, a machine that will not boot —
becomes an alert instead of a phone that says "queued" forever. No `/start` is sent for a
job queued while a worker is running another (a job in progress under a live lease): it
waits for that run, two hours of training and more, and a `/start` for it alerted after
the grace every time. The run in progress has `WORKER_HEARTBEAT_URL`, and the worker pings
this check when it claims the queued job afterwards.

**Neon** then sees no queries from an idle deployment and suspends its compute five
minutes after the worker's last poll. The first query after that waits for the compute to
start (Neon quotes a few hundred milliseconds); a connection the pool held across the
suspend is checked before use (`pool_pre_ping`) and replaced.

### Keeping the API awake

Since the 2026-11-22 phone-bundle correction, the `app` group uses
`auto_stop_machines = "off"` and `min_machines_running = 1`. One API machine stays
running in `iad`, serving uploads without an idle resume and keeping the Worlds
lease reaper (`app/worlds/lifecycle.py`) active between requests. The ledger remains
on `/worlds-data`; deploys, host migrations and failures still require a cold boot.
Deploy with the existing single-replica/`--ha=false` policy so separate machines do
not acquire independent Worlds ledgers.

**Cost:** one `shared-cpu-2x`, 2 GB API machine is always on and billed for the full
month, plus its storage. The previous estimate based on only a few awake hours per
day no longer applies. Worker and research machines still exit after five idle
minutes (`WORKER_IDLE_EXIT_S=300`, `RESEARCH_IDLE_EXIT_S=300`) and wake when work is
queued. Keeping the API awake does not keep these groups running.

`WORLD_API_MAY_SLEEP=false` now matches that runtime guarantee. All three
`WORLD_*_ALLOW_PROVISION` flags remain false; this change enables continuous lease
cleanup, not paid Worlds provisioning. The existing rules in
`.github/scripts/check_fly_toml.py` still require autostop off and minimum 1 before
paid provisioning can be enabled. No checker rule or existing rule test changed;
a configuration regression test asserts the always-on settings and disabled flags.
A Fly secret can override `[env]`; ensure no stale `WORLD_API_MAY_SLEEP=true`
secret overrides this declaration when deploying.

The API starts stopped capture/research workers after committing queued work. Its
20-second delayed recheck can run without an idle suspension; a process restart
can still lose that timer. `QUEUE_CHECK_URL` alerts for an unclaimed capture job,
and the worker also reaps abandoned calls on startup and before an idle exit.
The release command runs migrations in its own machine. The idle API's liveness
probe does not query Postgres, so Neon can still suspend once no clients query it;
`pool_pre_ping` replaces stale database connections when the next query arrives.

### Cold start

The globe, admin, upload and scan-view pages share a small API transport
(`apps/web/src/api/coldStart.ts`). GET, HEAD and OPTIONS retry network errors, timeouts
and HTTP 502/503/504 after 1, 2, 4, 8, 8, … seconds, within a 45-second total budget
including attempts and waits. Each attempt has a 10-second timeout, shortened to the
remaining budget. Caller cancellation stops both attempts and waits. POST, PUT, PATCH
and DELETE are never automatically retried by this transport.

After the first transient failure, the globe's existing notice area says
“Waking the server… this takes a few seconds after a quiet spell”. The note clears when
no requests are retrying or a budget is exhausted. Query retries are disabled so they do not
multiply the transport budget. If the API is actually down, exhausting a budget marks it
unavailable and clears the waking note, including for concurrent retries. Recovery reads
then make one attempt (at most 10 seconds) with no backoff or waking note. The catalog
polls every 5 seconds after a failed recovery attempt, and the built-in demo stays available
while those polls are pending. A successful API response clears the unavailable state so
a later sleep gets the full cold-start retry budget again. The offline catalog is requested
only after a budget is exhausted.

Measured probes (2026-10-23 UTC), supplied by the wrapper: from its machine to
`https://twin-api.fly.dev/api/v1/health/live` with `curl --max-time 90`, eight minutes apart.
These probes did not establish that every request started from a sleeping machine.

| Time (UTC) | HTTP | Total  | Time to first byte | Observation                                                                        |
| ---------- | ---- | ------ | ------------------ | ---------------------------------------------------------------------------------- |
| 04:57:09Z  | 200  | 0.22 s | 0.22 s             | The machine was evidently already awake.                                           |
| 05:05:10Z  | 200  | 1.14 s | 1.14 s             | Consistent with a resume from suspend.                                             |
| 05:13:11Z  | 200  | 6.89 s | 6.89 s             | TCP connect took 0.03 s; the wait was for the machine, not the network connection. |

None timed out: the earlier production timeout was **not reproduced** in these three
probes. The 45-second budget provides margin over the worst observed wait (6.9 seconds)
and a full cold boot (`fly.toml` estimates about 10 seconds or more to import the app).
The 10-second per-attempt timeout cuts and retries an attempt that is still waiting for
a boot; the server's boot carries on. The site-detail deadline allows this whole budget
plus one second for the final response or error to settle.

## Live Reality

### First production release

Use one reviewed revision for all four dispatches. The new dispatch workflow must
be present on the default branch for GitHub to offer it. Wait for each run to
finish before starting the next. Check that `FLY_API_TOKEN` can create apps and
allocate a paid IP in `FLY_ORG` (default `personal`), deploy both apps and stage
secrets on `twin-api`. An app-only token lacks those permissions. The existing
`API_WRITE_TOKEN` must match the operator credential on `twin-api`.

| Order | Workflow         | Inputs                                                | Check before continuing                                                                                                                           |
| ----- | ---------------- | ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1     | `scene-room.yml` | `target=both`, `skip_smoke=true`                      | Record the dedicated IPv4. Expect one running machine per app and HTTP 200 at `https://hex-scene-room.fly.dev/`. Discovery can fail until step 2. |
| 2     | `deploy.yml`     | `target=api`, `api_base_url=https://twin-api.fly.dev` | The release command upgrades Neon and the API loads staged credentials. Check API health, then run the Simulated smoke below.                     |
| 3     | `deploy.yml`     | `target=web`, `api_base_url=https://twin-api.fly.dev` | Open the Pages gallery with an operator session. Confirm the scene list and a live viewer join. Preserve the site's existing Land setting.        |
| 4     | `modal.yml`      | `smoke=true`, `iterations=500`, `tier=l4`             | Check the existing pipeline deployment and paid synthetic training smoke. Set `smoke=false` for deployment alone.                                 |

[The bootstrap](../.github/scripts/scene_room.py) creates missing Fly apps.
When the room lacks `LIVEKIT_KEYS`, it generates a random pair and passes it to flyctl over stdin,
stages `LIVEKIT_URL=wss://hex-scene-room.fly.dev`, `LIVEKIT_API_KEY` and
`LIVEKIT_API_SECRET` on the API, then stages the matching key map on the room.
Only the public IPv4 crosses steps. Keep the signing credentials exclusively in
Fly. The supervisor receives the API root and operator token. For later
releases choose `target=room`, `services` or `both` and leave `skip_smoke=false`
to join the intended room with an API grant. The public health check always runs.
Room deploys can interrupt sessions. Wait for scans to finish first.

### Simulated smoke

With the operator token in the environment, run from a machine with the Live
Reality dependencies and a free scene slot. Keep credentials out of shell
arguments and logs.

```bash
cd tools/live
uv sync --frozen
HEAVY_CPUS=8 heavy uv run python -m scripts.prod_smoke https://twin-api.fly.dev \
  --seconds 25 --expected-room wss://hex-scene-room.fly.dev
```

Expect exit zero and one JSON report with `ok`, `joined` and `deleted` true.
The Simulated phone and subscriber share a monotonic clock. Pose and mesh
p50/p95 measure send → room → receive in milliseconds. The first SPZ preview
and first stored mesh chunk times include worker startup and API polling.
After Stop, the fixture solves both mounts against a noisy simulated phone sweep, saves
calibrations and publishes the two Tapos. Check both registration results.
Use `--join-only` for the workflow's short check. Neither mode creates a capture
or requests GPU training.

The command disconnects clients, deletes only its own scene and checks for 404.
If interrupted, locate the exact `scanId` or scene UUID reported, confirm it is
the Simulated smoke, then use the operator-only `DELETE /api/v1/scenes/{scene_id}`.
The scene owns its sensors, calibration histories, events, versions, elements,
library objects and binary preview tiles in Postgres. They cascade together.
Independent archived captures and their R2 objects survive scene deletion.

### Network and worker checks

- `hex-scene-room` runs LiveKit 1.14.1 in `sjc` to keep the interactive phone
  and viewer path near West Coast users. Fly terminates HTTPS/WSS on 443 and
  forwards HTTP to 7880. ICE uses raw TCP 7881 and UDP 7882 on a dedicated
  IPv4. At boot `infra/livekit/start.py` resolves `fly-global-services` inside
  the machine and checks the UDP bind. `rtc.ips.includes` selects that exact
  local /32 for the UDP mux. `rtc.node_ip` advertises the allocated public IPv4
  with `use_external_ip=false` so STUN cannot substitute an egress address.
  Fly machines cannot reach that UDP port or ICE TCP through the proxy, so
  `start.py` also adds the machine's 6PN address (`FLY_PRIVATE_IP`) as a /128.
  It matches no `node_ip` rule and stays an unrewritten host candidate, which
  the `hex-scene-services` workers use directly over the private network.
  Each worker logs `room_joined` with the selected `path` (expect
  `udp fdaa:…:7882 host`), or one `room_join_failed` line with `stage` and
  `reason` after the SDK's three retries.
- Verify the selected candidate pair and actual media on a phone over Wi-Fi
  and cellular. Repeat with UDP blocked and check ICE TCP 7881. A successful
  HTTPS probe covers only signaling. There is no TURN relay for networks
  blocking both media ports.
- `hex-scene-services` runs in `sjc` beside the room (moved from `iad`,
  2026-12): phone video reaches the workers in-region, and each preview and
  revision write now crosses to `twin-api` in `iad`. The supervisor logs
  `api_latency` (p50 and max of its `/scenes/active` round trips) every two
  minutes; compare it and the smoke's `firstLiveElementSeconds` with the `iad`
  figures, and set `primary_region = "iad"` again if the writes cost more than
  the media path saves. Drain sessions and stop the old supervisor before
  relocating. The bootstrap only destroys stopped services machines outside
  `primary_region` so the deploy can recreate one there. It has no
  public listener. Keep one machine for the room.
- **One live builder per scan.** `hex-scene-services` is a pool of six machines
  (`flyctl scale count` in `scene-room.yml`), stopped until needed. A wake keeps
  one idle builder up; a scan takes it, and the next wake or waiting scan starts
  another. The API assigns scans in memory
  (`apps/api/app/services/live_builders.py`), so it must stay one machine. With
  all six busy, builders share up to `MAX_SCENES` each (twelve scans), and later
  scans wait. A silent builder's scan moves to another after 30 seconds.
  **Deploy the API before the services, and roll the services back before the
  API**: a builder refuses an API that does not assign scans and logs
  `discovery_failed` with `NotAssigned`.
  The supervisor polls `GET /api/v1/scenes/active` every two seconds (four while it builds a scan). Only
  connected, non-retired sensors count. Stop ends recording while observation
  may continue. Empty scenes retain a slot for 30 seconds. `MAX_SCENES` defaults
  to 2. Check JSON `scene_start`, `worker_start`, `worker_exit`, `scene_stop`
  and `discovery_failed` lines. Worker retries back off to 60 seconds.
  The supervised workers are `buildup`, `change` and `refine`. The Agent model
  layer stays empty until a reviewed harness version publishes. Archived scripted
  shapes stay stored and hidden. [Modeling](agent-runner.md) runs separately as
  the HWGeekom user service `scene-modeling.service`.
  Generate a separate random value with `openssl rand -hex 32` and store it as the
  `AGENT_WRITE_TOKEN` Fly secret on `twin-api`. On HWGeekom set the same
  `AGENT_WRITE_TOKEN` and `API_BASE_URL=https://twin-api.fly.dev/api/v1` in
  `~/.config/hexapod/modeling.env` (mode `0600`). Keep `API_WRITE_TOKEN` off
  HWGeekom. Restart the user service after rotating the secret on both sides.
- The change process tracks movers, checks registration and consumes the
  refinement listener's per-scene queue. It uses the floor tile when available.
  After a phone scan stops, it can fit the room from stored mesh chunks and
  infer a missing floor from the lowest mesh point. Without enough geometry
  it waits for a usable baseline.
  The home hub still owns RTSP, private baseline files and image-based mount
  solves. Cloud subscribers reject lost or drifting mounts. The scene image
  uses the CPU SPZ path. The separate Modal release handles pipeline jobs.
  See [device preflight](../apps/ios/SDK_PREFLIGHT.md#production-scene-preflight--2026-12-20).

### Idle stop, pre-wake and the GPU budget

Both apps stop when nobody needs them, and are started again before a scan:

- **Room.** Fly's proxy stops `hex-scene-room` once no proxied TCP connection is
  open (`auto_stop_machines = "stop"`, `min_machines_running = 0`). Phones,
  viewers and workers all hold a signaling WebSocket on 443 for their whole
  session, so a live room is never stopped under a scan; UDP media neither keeps
  it up nor starts it. Any request on 443 starts it.
- **Services.** The supervisor exits 0 after `SERVICES_IDLE_EXIT_S` (600 s) with
  no active scene, no worker group and no wake reported by the API
  (`X-Live-Wanted-Age` on `/scenes/active`), logging `services_idle_exit`.
  Restart is `on-failure`, so the machine stays stopped. Discovery of a room Fly
  reports stopped answers `[]` without asking it (which would start it), so
  neither the supervisor nor an open index page keeps the room up.
- **Pre-wake.** The iPhone app calls `POST /api/v1/live/wake` (phone key) when it
  comes to the foreground, and the web viewer (write token) when a place opens.
  The API starts the stopped machines through the Machines API with
  `LIVE_ROOM_FLY_TOKEN` and `LIVE_SERVICES_FLY_TOKEN`, deploy tokens each scoped
  to one app, which the bootstrap stages on `twin-api` (deploy the API after the
  first services release to activate them; until then the route answers
  `unmanaged`). A phone grant also wakes them off
  the request path. Answers are shared for 15 s (3 s while starting) and bucketed
  per client, so repeated wakes start nothing twice.
- **GPU budget.** The live-preview L4 (`buildup --gpu`, infra/modal/live_preview.py,
  `max_containers=1`, `scaledown_window=30`) asks `POST /api/v1/live/gpu` before
  every call. One worker at a time reserves 180 seconds (120 s timeout,
  30 s idle and 30 s startup allowance). A successful call replaces that debit
  with estimated usage including idle. A lost reply leaves the full debit.
  Less than 180 seconds of budget or UTC day remaining means CPU only.
  This limits admissions. Compare actual billed time with the estimate.
  `LIVE_GPU_DAILY_SECONDS`
  on `twin-api` (default 7200, two L4 hours per UTC day; 0 = CPU only) caps it;
  capped, tiles keep their CPU preview and the worker logs `gpu_budget`. Phones
  qualify always, fixed cameras only for 60 s after the change worker commits a
  `moved`, `removed` or `added` event. The supervisor does not pass `--gpu` today,
  so the scene image runs CPU only until that is turned on.

Measure scan start from cold with `scene-room.yml` and `full_smoke=true`,
`cold_smoke=true`: the smoke skips deployment, waits up to 15 minutes for both
apps to stop naturally, wakes them once as the app does, starts the scan at once and reports
`wake`, `roomJoinedSeconds`, `firstLiveElementSeconds`, `firstSplatSeconds` and
`firstMeshSeconds`. A run without `cold_smoke` gives the warm figures.

### Cost and rollback

For planning, allow approximately $2/month for one dedicated IPv4, $10–15/month
for the `shared-cpu-2x` room with 2 GB and about $54/month for each
`performance-1x` builder with 4 GB if they ran around the clock; with idle
stop they bill only while scanning, observing or within the idle windows above
(not yet measured). These are budget assumptions.
Confirm current regional prices before dispatch. Add inter-region media
traffic, public egress, Neon compute and preview storage, and any Modal runs.
The address incurs charges while allocated, even when machines are stopped.

For a worker regression, stop the services machine and redeploy the last
known-good revision with `target=services`. For a room regression, drain sessions,
retain the IP and key map and redeploy the last good room revision. Revert the
Pages deployment and API image as needed, keeping the database compatible
with both versions. Preserve the pre-release backup and avoid downgrading a
live database. Roll Modal back by dispatching its previous revision with
`smoke=false`. Repeat the join and full smoke after recovery.

A rerun preserves existing room keys. If Fly has the room key map but has lost
the API pair, first drain sessions. Recover the pair from an authorized backup
or intentionally unset `LIVEKIT_KEYS` on the room with `--stage` and repeat
steps 1 and 2 to rotate both sides. Old grants will expire or fail to reconnect.
To turn idle stop off, set `SERVICES_IDLE_EXIT_S = "0"` and the room's services
back to `auto_stop_machines = "off"`, `min_machines_running = 1`, and redeploy.
To retire the feature, stop the services and room machines, remove the LiveKit
settings on the API and redeploy it. Release the dedicated address only after
confirming it is no longer needed for rollback.

## GPU training — Modal

Lane 2 (`photo-reconstruct`: a phone or desktop video in, a placed splat out) splits
across two machines, and the split is one fact: **only a stage that declares `gpu:` leaves
the worker.** In `tools/pipeline/recipes/photo-reconstruct.yaml` that is four stages:
`pose`, `align` and `quality` on tier `cpu4` (Modal's CPU box: 4 cores, 8 GB, no GPU), and
`train` on tier `l4`. Everything else runs on the Fly worker, exactly as Lane 1 does.
Production confirmed the split on 2026-10-22: those four ran on Modal, the rest on the
worker.

Large captures now default to `pose.backbone: auto` (200+ pose-input frames): solve a backbone
selected by viewpoint coverage, then register the remaining frames and run bounded
bundle adjustment. `backbone: off` keeps the previous path. Job ecbcdda1 on 2026-11-09
registered 954/2,037 beach frames in 1 h 43 min with incremental mapping still growing.
The new cpu4 time model plans the same frame count with 300 anchors at about 64 minutes
on COLMAP 4.2, versus about eight hours incrementally. This is an extrapolation,
excluding transfers and retries, not a production runtime measurement. Backbone size
grows with coverage; unordered photos can retain every frame. The six-hour pose stage
limit stays unchanged. Inspect `poses.json.backbone`, registration counts, reprojection
error and phase timings on the first approved production run; see
[the pose method and limits](../tools/pipeline/README.md#coverage-backbone-then-registration).

| Where        | What runs                                                                           | Why there                                                                                                             |
| ------------ | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Fly `worker` | `normalize` (ffmpeg), `georeference`, `place`, `confidence`, `package` and the rest | light CPU work; the worker already holds the upload                                                                   |
| Modal `cpu4` | `pose` (COLMAP 3.9.1), `align`, `quality`                                           | more memory and sustained CPU than the 2 GB worker has ([below](#the-worker-image-carries-colmap)); billed per second |
| Modal GPU    | `train` (gsplat 1.6.0, source `512d366b`)                                           | needs CUDA; billed per second only while it runs, so an idle deployment costs nothing for it                          |

`fly.toml` sets `WORKER_RUNNER=cloud` and `WORKER_CLOUD_PROVIDERS=modal`. The worker then
calls `run_stage_<tier>` in the Modal app `twin-pipeline` (`WORKER_MODAL_APP`'s default),
with `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` from its Fly secrets. The GPU container moves
bytes through the **private** bucket under `runs/<run id>/`, using the Modal secret
`twin-object-storage`. Until the app is deployed, a Lane 2 run should fail at `pose`, its
first remote stage, on the function lookup (not observed). Lane 1 is unaffected either way.

### Deploying it, and proving it

**Full-data release requires Harrison's OK before deployment.** Deploy neither Modal nor
Fly from this edit-only port. Claude reviews and opens the draft PR. Release the
pipeline worker/recipe, the phone web bundle (native size by default), and the Modal image:
the latter adds the guarded resume source
extension, no-holdout Dataset adapter, streamed PLY export and 16 GiB GPU host reservation.
The image's CPU acceptance check parses the checkpoint CLI and verifies all-frame Dataset
indices and byte-identical streamed SH3 payloads. These local checks do not prove CUDA,
provider pre-emption or object-storage throughput; use the existing non-production smoke
path below after approval. Keep the source-compile cache: a changed pipeline layer still
runs acceptance checks, while a cold CUDA rebuild can take over an hour (details below).
A worker with new default checkpoint flags requires this new training image.

At surveyed rates, 2 cores + 16 GiB adds $0.222192/hour beside a GPU; L4 total is
$1.021392/hour, $0.063936/hour above the old 8 GiB reservation. A beach-sized scan uses
all 2,036 registered native frames and at least 60k equivalent steps. Recipe v17
promotes its 8.05M density target to one L40S and fills its roughly 14.0M ceiling before considering blocks. The campaign's single-GPU full-data
run measured 157 minutes / $2.73; it is not a quote for the new block/cap/checkpoint path.
The six-hour function timeout and existing retry limits remain in force. Single-call
pre-emption and immediate block-call retries resume from the last synced 5k checkpoint.
Recovery of unfinished blocks across whole-stage retries and automatic timeout relaunch
remain deferred; completed blocks already survive.

**Recipe v17 capacity and spending.** `photo-reconstruct` now sets MCMC
`opacity_reg: 0.002` for every scan, including the shared-recipe Preview; Preview keeps
its fixed cap, image size and schedule. The default `budget_mode: auto` measures a
density target at 0.1 Gaussians per finest-view surface pixel, chooses the smallest
fitting tier from L4 → L40S → A100-80 up to `max_gpu_tier: l40s`, then budgets
by **B'**: **min(tier ceiling, 2.5 × density target)** with default
`budget_headroom: 2.5`. At native 1080x1920 the ceilings remain
about **6.72M / 14.0M / 23.7M**. The beach's 8.05M target therefore plans **about
14.0M on one L40S**. **0.5M → 1.25M** and **5M → about 6.72M on L4**.
A 50M target splits into four L40S blocks, each capped at about **14.0M**.
Each block applies the same rule to its own target and allocated tier. With
`max_gpu_tier: a100`, bigger GPUs are considered before blocks.

Set `budget_headroom: null` to opt out with rule B (also used when absent): retain
the density target on the recipe's base tier and fill promoted tiers' ceilings.
The beach's LPIPS improved through 20M (2.5x its target) with flat PSNR at
opacity_reg 0.002; there is no evidence beyond that. `budget_mode: density`
forces headroom 1.0 (8.05M on L40S for the beach);
`budget_headroom: 1.0` also keeps density-sized caps. `budget_mode: gpu-max`
explicitly targets the configured maximum's ceiling. `budget_max` remains a lower
per-pass cap and integer `cap_max` remains a fixed override. Explicit per-pass
limits can still force blocks. Train metrics record the density target
(`budget.densityTarget`, also `raw`), chosen tier (`gpuTier`), tier ceiling
(`memoryCeiling`), final cap (`capMax`), reason (`tierReason`) and headroom
(`budgetHeadroom`: null for rule B, 1.0 for density).

Using the repository's surveyed price table, L40S is **$1.9512/h GPU-only versus L4's
$0.7992/h**, or **$2.173392/h versus $1.021392/h** with the same 2 cores and 16 GiB.
A100-80 is **$2.722192/h** including reservation, another 25% per hour over L40S.
L40S is the default maximum to bound spend; A100 is an explicit override. Neither
avoiding blocks nor the beach's improving LPIPS establishes a cheaper per-scan price
at higher counts. More gaussians mean slower steps and can increase time and per-scan
cost with headroom; `budget_mode: density` keeps
density-sized counts. Existing dollar caps, retries and timeouts still apply; the running
cost estimate and attempt ledger use the chosen tier's rate and reprice an actual
fallback from the reported GPU. Fallbacks are capacity-filtered before submission;
a 14M call cannot land on an L4/A10. Promoted calls use the existing dedicated
`run_stage_l40s` / `run_stage_a100` functions, without requiring new Modal function names.
An admitted L40S/A100 head gets at most five minutes pending (or the configured
shorter pending limit). A capacity error or that bounded wait records the failed
call and excludes its tier for this run, including worker retries/deploys. Admission
tries A100 only when allowed; otherwise it recalculates an L4 budget and splits into
blocks. The default applies min(L4 ceiling, 2.5 × block density target); rule B
with null headroom keeps each L4 block's density target. Each unavailable tier is tried once; ordinary
training failures do not trigger re-planning. Reasons and exclusions are in the log,
call requests, attempt ledger and successful step's `trainAdmission` metric. Jobs
without `max_gpu_tier` retain their recipe tier (including saved v16 jobs); v17 opts
in explicitly. A fixed A100 bench allocation accepts a lower recipe maximum.

**Offline checks for this policy (2026-11-09).** At the supplied measured beach rate
of about 9.7 steps/s at 10M, 60k steps take 1.72 h ($3.73 with L40S reservation).
Assuming time per step scales linearly with count, 14M projects about 6.93 steps/s,
2.41 h and **$5.23 training**, before startup, transfers, exports and other stages.
That is below the $25 job cap; the cap buys about 11.5 L40S hours in total. This is
an extrapolation, not a measured 14M rate or a whole-job price guarantee.

The density survey now streams all observations in chunks of at most **65,536**,
including a single long point track; image metadata counts also stream. It retains
only point positions/finest footprints (32 bytes per point), compact camera lookup
arrays and fixed chunk buffers before the surface calculation. Memory scales with
points and images, not the total observations; there is no subsampling or estimation
error. Small fixtures match the previous whole-array footprints and surface results
exactly across chunk boundaries. The former survey peaked at **1,687 MiB for 1M
points/20M observations** and **2,449 MiB for 1M/30M**, unsafe on the 2 GB Fly worker.
The new full surveys peaked at **255.09 MiB RSS / 220.41 MiB traced allocations**
for 1M/20M and **255.08 MiB RSS / 220.41 MiB traced allocations** for 1M/30M
(including surface aggregation, under the 600 MiB target). Reproduction is in the
[pipeline README](../tools/pipeline/README.md#density-survey-memory).

The survey stays on the CPU worker because admission must choose the tier before
submitting a GPU call; moving it into a GPU container would allocate a card before
knowing which one fits and require another dispatch to change tiers. Containers
repeat the same bounded survey on their assembled dataset. The memory measurements
cover the survey process, not the worker's full resident set or models with more than
1M points. A v16 block checkpoint is isolated in its own lane; even if copied into
the v17 whole-scene lane, the changed checkpoint identity discards it and restarts at
step zero (offline stand-in test), without restoring incompatible optimizer state.

Deploy the worker and its matching pipeline image together so both use the shared
admission policy. This change has local stand-in coverage only, with no network or GPU
run. [Opacity and capacity evidence](../tools/pipeline/README.md#opacity-and-gpu-capacity-recipe-v17)
records the measurements, Preview choice and settings.

The image uses gsplat source commit `512d366b67073d77ca099ede742683c165dfc23b`,
torch 2.9.1+cu128 and CUDA 12.8.1. Recipe v16 changes production data defaults;
[full data by default](../tools/pipeline/README.md#full-data-by-default-recipe-v16) records
the measured basis, settings, cost effects and recovery boundaries.
PR #116 measured Beach on one seed: baseline A (1.5.3) **25.17/0.753/0.301**
PSNR/SSIM/LPIPS, **98 min, $1.57**, versus upgraded plain **25.34/0.755/0.295**,
**75 min, $1.23**. The +0.17 dB is within Spool's 0.22 dB seed spread; quality improvement
is not established. This extraction excludes the experimental quality stack.

One upstream behaviour change affects `strategy: default`: 512d366b fixes the opacity
reset condition that was always false in 1.5.3. Opacity now resets every 3000 steps
(before schedule scaling, during refinement). The production recipe uses `mcmc` and
is unaffected.

**Deploy time:** gsplat now compiles from source in a dedicated 16-core, 48 GB build
step (two-hour timeout). The default Modal builder failed to finish within two hours;
with sm_80 + sm_89 on 16 cores, one source alone took 68 minutes. The image therefore
builds `CUDA_ARCHS="8.0"`: sm_80 runs on A100, A10, L4 and L40S by same-major
compatibility. Other GPU architectures are not validated by this build. Unchanged
layers are cached; allow a long first deploy, not the old wheel image's eight minutes.
The header comments in `.github/workflows/modal.yml` still describe the 1.5.3 wheel
and a 15–30 minute build. That job's 90-minute timeout may not cover the first source
build; use the operator deploy below when the image is not already cached.

Before replacing production, deploy this checkout under a **non-production app name**
and run the production stage/transfer path against it. From the repository root, with
Modal 1.5.5 and boto3 available to the pipeline interpreter, Modal credentials configured,
and local `OBJECT_STORAGE_*` matching the existing `twin-object-storage` private-bucket
secret (endpoint URL, access key, secret key, bucket, optional region):

```bash
# Once, in a network-enabled operator shell (not part of the offline checks):
uv pip install --python tools/pipeline/.venv/bin/python modal==1.5.5 boto3
export PATH="$PWD/tools/pipeline/.venv/bin:$PATH"
export TMPDIR="$PWD/tools/pipeline/.tmp"
modal deploy infra/modal/app.py --name twin-pipeline-gsplat-upgrade-smoke
tools/pipeline/.venv/bin/python infra/modal/smoke.py \
  --app twin-pipeline-gsplat-upgrade-smoke --iterations 500 --tier l4 \
  --work tools/pipeline/.tmp/gsplat-smoke
```

`modal deploy --name` overrides `modal.App("twin-pipeline")`; `smoke.py --app` passes
that name to `ModalAdapter`. Neither changes the worker's production app setting.
The smoke renders synthetic frames locally, runs COLMAP on the named app's `cpu4`
function and trains on its L4. It writes frames, poses, transfer checksums, checkpoints
(including live previews) and outputs under **`runs/smoke-<UTC timestamp>/`** in the
private R2 bucket. It deletes that prefix in `finally`, on success or failure; a cleanup
error is reported on stderr and requires manual removal of that prefix. It never
publishes to the public bucket or registers a capture. Local outputs remain under
`--work`. This extracted image's deploy and GPU smoke have not been run locally.

When storage credentials exist only in Modal, run from the repository root with a
Modal-authenticated CLI: `modal run infra/modal/smoke_remote.py --app-name twin-pipeline-gsplat-upgrade-smoke --iterations 500 --tier l4`.
This starts an ephemeral `twin-pipeline-smoke-runner` CPU app using `cpu_image` and the
`twin-object-storage` secret; it neither deploys nor needs local storage credentials or
COLMAP. It calls the same `smoke.py` main, assertions and cleanup: pose still goes to the
target's `cpu4` with apt COLMAP 3.9.1, and train goes to its GPU. The supported pycolmap
`colmap: "4.2"` path would change this smoke's pose engine, so it is not selected.
The default target is the isolated upgrade app; `twin-pipeline` requires an explicit
`--force-production`. R2 writes stay under the smoke's private `runs/smoke-<UTC timestamp>/`
prefix, deleted on success or failure as above; container-local outputs are ephemeral
and the summary is printed in Modal logs. This remote wrapper has not yet been run on Modal.

`.github/workflows/modal.yml`, in one job:

1. It checks that the secrets are present: `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`,
   `CLOUDFLARE_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and the variable
   `R2_BUCKET`. It reads nothing `provision.yml` does not already read.
2. It creates or updates the Modal secret `twin-object-storage` from that R2 pair, via a
   JSON file, so the values never reach a command line.
3. It runs `modal deploy infra/modal/app.py`. The image's last build step runs
   `infra/modal/check_trainer.py`, so an image whose trainer refuses the pipeline's argv
   fails the deploy instead of the first real capture.
4. It runs a smoke (`infra/modal/smoke.py`). Forty 640×480 renders of the committed
   synthetic tree go through COLMAP on Modal's `cpu4`, then 500 gsplat steps on a Modal L4
   through `CloudRunner` → `ModalAdapter` → R2, then georeference, placement and
   packaging. Smoke-only parameters hold out every eighth frame for evaluation and disable
   frame-based schedule scaling, growth and convergence so `--iterations` is the exact
   step count; production still trains on every frame with its frame-scaled schedule.
   It asserts that gaussians came back, that PSNR was read from gsplat's own stats file,
   that every step ran, that `gsplatVersion` is `1.6.0`, that no `.pt` resume state remains
   in the train stage's checkpoint directory after success, and that a tileset was written.
   The remote coordinator uses these same parameters and assertions. It deletes its
   `runs/<run id>/` keys afterwards.

It runs on a push to `living-models` that touches `infra/modal/**`, the
pipeline's modules or recipes, `tools/captures/*.py` or the workflow itself. The image
carries a copy of the pipeline, and the `train` stage's own code runs inside it, so any of
those changes is a change to what the GPU box runs. Each such push costs a smoke. Once it is on
`main` it can be dispatched from the Actions tab (smoke on or off, steps, tier).

**Cost.**

List prices: an L4 is $0.000222/s, $0.80 an hour (read 2026-09-22); `cpu4` is $0.2526 an
hour. Everything below was **measured** on 2026-10-22 from the jobs API's per-stage
metrics (billed seconds and dollars per remote call), recipe `photo-reconstruct` v15.

- **A smoke: $0.014.** `modal.yml` run 39854929950, 500 steps on the synthetic tree's 40
  frames at 640×480. `train` on the L4: 40.9 s billed, $0.0109, 4.5 s in the queue.
  `pose` on `cpu4`: 40.9 s, $0.0029. Held-out PSNR 21.9, SSIM 0.72, LPIPS 0.44; 5,966
  gaussians.
- **The first deploy** also builds the image on Modal's builders, once: here, the deploy
  in the same run as that smoke. That historical build used a gsplat wheel; the source build above now
  compiles gsplat as well as fused-ssim with nvcc. Later deploys reuse every unchanged layer.
- **Two real iPhone captures**, in production:

  |                              | Pumpkin (`IMG_3081.mov`)                                  | Spool                                         |
  | ---------------------------- | --------------------------------------------------------- | --------------------------------------------- |
  | Job                          | `71556411-f25a-481e-8508-e0265c7adfb0`                    | `ec644db5-ceaf-4c01-bf89-b261623327c2`        |
  | Wall time; total cost        | 23.4 min, **$0.3098**                                     | 45.1 min, **$0.6035**                         |
  | `normalize`                  | 56 frames, 900×1600                                       | 179 frames                                    |
  | `pose` (`cpu4`)              | 104.3 s, $0.0073; 56 of 56 registered                     | 225.3 s, $0.0158; 179 of 179 registered       |
  | `align` (`cpu4`)             | 21.3 s, $0.0015; unaligned                                | 18.2 s, $0.0013; unaligned                    |
  | `train` (L4)                 | 1,126.6 s, $0.2996; 4.1 s queue                           | 2,197.2 s, $0.5844; 83.3 s queue              |
  | Steps                        | 26,971 of 27,900 (stopped early)                          | 31,861 of 35,400 (stopped early)              |
  | Gaussians trained            | 711,907                                                   | 1,388,939                                     |
  | Held-out PSNR / SSIM / LPIPS | 24.0 / 0.78 / 0.14 (49 train, 7 val frames)               | 26.4 / 0.87 / 0.11 (156 train, 23 val)        |
  | `quality` (`cpu4`)           | 18.9 s, $0.0013; 69.1% kept: 539,215 packaged in 14 tiles | 28.6 s, $0.0020; 69.2% kept: 978,455 packaged |
  | `confidence`                 | 91% of scored cells weak                                  | 98% of scored cells weak                      |

  "Unaligned" is expected: a phone video has no reference, so it is placed by its GPS,
  ±10 m.

- **Rule of thumb, from those two:** the L4 training is about 97% of a capture's cost, at
  about 20 s of L4 per input frame (1,127 s for 56 frames, 2,197 s for 179). A phone
  capture of 1–3 minutes costs about $0.3–0.6.
- **Neon:** not measured separately. A job writes a few rows.
- **Idle costs nothing.** No container stays warm.

**For whoever films the next capture.** Both captures are mostly "weak" in the confidence
map because they were filmed from above only, with gaps around the subject. The pipeline's
capture tips said so: about 75° (Pumpkin) and 165° (Spool) of the circle around the
subject had no frames, and Pumpkin also had no low loop at subject height. Walk all the way
around, then do a second, lower loop; that is what raises confidence.

`rehearse` it locally first if you have changed it. That runs the same flow with a
subprocess in place of Modal, a directory in place of R2, and the test suite's stand-in
trainer:

```bash
cd tools/pipeline && uv run python ../../infra/modal/smoke.py --rehearse --work /tmp/smoke
```

### The worker image carries COLMAP

`infra/api.Dockerfile` is built on `ubuntu:24.04` for one package: `colmap` 3.9.1, the
version every finding in `tools/pipeline/sfm.py` was measured on. Debian bookworm has 3.8.
The COLMAP closure is 176 packages, about 370 MB installed. It lands on the `app` machines
too, because Fly runs one image for both process groups. `QT_QPA_PLATFORM=offscreen` is set
because COLMAP links Qt. ffmpeg is not a system package: the pipeline uses the binary in
the `imageio-ffmpeg` wheel. CI's `image` job asserts the COLMAP version and the variable
against the built image.

**`pose` does not run on the worker.** It runs on Modal's CPU box, tier `cpu4` (4
physical cores, 8 GB, no GPU), from its own Ubuntu 24.04 image with COLMAP 3.9.1. The
worker stays `shared-cpu-2x` with 2 GB, which is right for Lane 1 and for supervising
Lane 2, and wrong for doing `pose` in place:

- **Memory.** COLMAP's feature extraction peaked at **1.7 GB** resident, measured on
  1080×1920 iPhone frames at the recipe's 1600 px and 4 threads. With the worker's own
  Python processes alongside, 2 GB would be an out-of-memory kill waiting to happen.
- **CPU.** `pose` on 100 frames is roughly **40 minutes of 4 busy cores** (extrapolated;
  `tools/pipeline/README.md § Where pose runs`), and Fly's shared CPUs are throttled
  under sustained load.

Priced 2026-09-23, `iad`: a Fly worker big enough (`performance-4x`, 8 GB) is
**$124.00 a month**, always on; `shared-cpu-4x` with 8 GB is $23.66 but throttled. Modal's
`cpu4` is **$0.2526 an hour, billed per second only while a capture is posed** -- about
$0.17 for the 40 minutes above. The cost of that choice is one more round trip: the
frames go up to R2 and the poses come back, which for 100 JPEG frames is tens of MB.

**Why COLMAP is still in the image, then.** Checked 2026-10-02 with dropping its ~370 MB
in mind: `georeference` (`exif_gps`) declares no `gpu:`, so it runs on the worker under
every runner, and it calls `colmap model_aligner`. With `WORKER_RUNNER=local` — a
development box, a deployment without Modal — `pose` runs on the worker as well. And CI's
`image` job asserts `sfm.colmap_version() == "3.9.1"` in the built image. Taking it out
would mean moving `georeference` to Modal too, or reimplementing the alignment.

### Disk: the 20 GB volume

A Lane 2 run in flight holds several things on the worker's volume at once:

- the upload (a phone video is 0.1–2 GB a minute);
- native decoded video frames (Preview alone samples/caps candidates), plus normalized
  frame outputs while the run is in flight;
- COLMAP's database;
- the trained PLY coming back from Modal (hundreds of MB);
- the packaged tiles.

When a run ends — finished, failed or cancelled — the worker deletes `inputs/` and every
stage's `work/` (`WorkerConfig.tidy_finished_runs`, on by default). That leaves `out/`,
`step.json` and `checkpoint/`, which is everything "retry from this stage" reads: a few
hundred MB per legacy Lane 2 run. Successful training deletes `checkpoint/resume/`
**before the final mirrored sync**, so the worker receives no optimizer state for a
finished train; completed coarse/block passes release their own lanes. Failed or pre-empted
passes retain it for retry. Small live snapshots, seeds, priors and block records remain.

**The committed `fly.toml` still provisions 20 GB; full-data runs need a larger budget.**
Near the native L4 cap, two recovery checkpoints alone can occupy roughly 10 GB. A failed
attempt can bring them back to the worker. For an 8 GB upload, upload + recovery pair +
the desired 5 GB free margin is already **8 + 10 + 5 = 23 GB**, before native frames,
COLMAP outputs, PLYs, packaged tiles, retained runs or the concurrent CPU-only ingest.
Deleting finished resume state prevents ~10 GB accumulating per completed train, but does
not make 20 GB adequate for that in-flight case. Size the volume for the actual upload,
frames and output estimate plus retry state before rollout; extend it with
`fly volumes extend` (no redeploy). The 5 GB claim-time guard checks current free space,
not future peak use. Checkpoint transfers stream to disk rather than loading multi-GB
state into the worker's 2 GB RAM.

The worker also checks before it claims. Below `WORKER_MIN_FREE_GB` (5) free it evicts
the workdirs of runs that ended more than `WORKER_EVICT_AFTER_DAYS` (2) ago, oldest
first; if that is not enough it does **not** claim, and logs `NOT CLAIMING` at error
level once a minute — the job stays queued (and alerts, with `QUEUE_CHECK_URL`) instead of
failing on a full disk after its download. A run whose workdir was evicted still retries;
it starts over from the upload.

That is also why the worker has one general slot and not two: a second Lane 2 run in
flight is a second upload, frame set and database on the same volume (and a second GPU
billed). The second slot is CPU-only (`WORKER_CPU_ONLY_SLOTS`) and takes only
`splat-ingest`, whose run holds the uploaded splat, its normalized copy, the packer's
sorted working file (about the splat's size) and the tiles — a few times the upload while
`package` runs, not measured on this volume. A very large ingest beside a very large video
is the case that wants `fly volumes extend`.

### Uploads: what the API accepts

Nothing in the upload path limits size or type, and a video needs nothing Lane 1 did not:

- **Size.** Parts are 8 MiB until a file would need more than S3's 10 000. Past 78 GiB the
  part size grows (`choose_part_size`), so the only ceiling is the provider's. R2 and S3
  both allow 5 TiB for one object.
- **Part URLs** are presigned 32 at a time (256 MiB of upload per window), so a 12 GB video
  never needs one response of 1 500 URLs.
- **Content type** is whatever the client declares, stored on the object;
  `application/octet-stream` otherwise. Nothing routes on it: Lane 2 opens whatever it
  is given with ffmpeg, and Lane 1 reads a splat by its extension and header.
- **The worker streams the upload to disk** (`ObjectStorage.download_file`). It never
  holds the file in memory, which matters on a 2 GB machine.
- **Which lane runs is the client's choice.** `POST /captures/{id}/process` takes a
  `recipe`. A video must be sent as `photo-reconstruct`. Sent as `splat-ingest`, it fails
  at `normalize` naming the formats Lane 1 reads (`.ply`, `.spz`), not silently.

## Builds on Modal

`BUILD_RUNNER=modal` moves builds off the one Fly worker machine. Queueing a job spawns
`twin-builds.run_build` (`infra/modal/builds.py`), a Modal CPU container (8 cores, 32 GB,
100 GB scratch) that runs the same `Worker` loop with one slot: it claims a job with the
usual `SKIP LOCKED` lease, runs the stages without `gpu:` itself, dispatches the ones with
`gpu:` to `twin-pipeline` as before, claims again while the queue has work, and exits
after 45 s idle. Up to `BUILD_MAX_CONCURRENT` (default 10) run at once. Research stays on
Fly. The default, `fly`, keeps today's behaviour, so deploying the code changes nothing.

Turning it on, in order (each step is the operator's, and none spends money until a scan
is built):

1. Create the Modal secret `twin-builds-env` with the Fly worker's own secrets:
   `DATABASE_URL`, the `OBJECT_STORAGE_*` set, `OBJECT_STORAGE_PUBLIC_BUCKET` where set,
   `QUEUE_CHECK_URL` and `WORKER_HEARTBEAT_URL` where set. Nothing else: the container
   calls `twin-pipeline` with Modal's own in-container credentials.
2. `modal deploy infra/modal/builds.py` from the repo root (the image is
   `infra/api.Dockerfile`, so the first build takes a while).
3. On the API: `fly secrets set BUILD_RUNNER=modal` (the API already holds
   `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` for the worker image). Queue one scan and watch
   it claim in the Modal dashboard.
4. Keep the Fly `worker` machine: stopped, it costs only its volume, and the API starts it
   when Modal cannot be reached. Rolling back is `BUILD_RUNNER=fly`.

**A test copy** deploys its own app and secret in its own Modal environment, so a test
build never reads production's database or bucket:
`BUILD_MODAL_APP=twin-builds-test BUILD_MODAL_SECRET=twin-builds-test-env modal deploy --env staging infra/modal/builds.py`,
and the test API sets `BUILD_MODAL_APP=twin-builds-test` and `BUILD_MODAL_ENVIRONMENT=staging`. Its GPU stages look up
`WORKER_MODAL_APP` (default `twin-pipeline`) in the same environment, so `infra/modal/app.py`
is deployed there too, with that environment's own `twin-object-storage` secret.

A container that dies loses its lease; Modal retries the call (3 times), and the next
container reclaims the job from its recorded stages. A job queued and never claimed still
trips `QUEUE_CHECK_URL`.

**Finished models in R2.** With `PREVIEW_OFFLOAD=true` (off by default; set it on the API,
the Fly worker and in `twin-builds-env`), a finished model's GLB level of 1 MB or more is
written to the private bucket at `places/<scene>/previews/<version>` and its row keeps
only `object_key` (`app/services/blob_store.py`, migration 0059). The preview route
streams it, or, with `PREVIEW_REDIRECT=true`, answers 307 to a 15-minute presigned link
so the browser loads it from R2 directly (the private bucket's CORS rule already allows
GET). Rows already moved stay readable with the switch off, but a rollback to code from before
0059 serves them empty, so turn it on only once that release is staying. Models written before this stay inline until
`python -m app.scripts.offload_previews --apply` moves them (dry run without `--apply`).

## Database — Neon

Any PostgreSQL 16 with `CREATE EXTENSION postgis`. The first migration creates the extension
if the role is allowed to; on a managed service that does not allow it, enable PostGIS in the
console first. On Neon the owner role may create it, so `provision.yml` runs
`CREATE EXTENSION IF NOT EXISTS postgis` over `psql` and a refusal is a named failure there
rather than an opaque one inside `release_command` later.

The connection string must use the `postgresql+psycopg://` scheme (SQLAlchemy's driver
selector), which is **not** the scheme the provider hands you — rewrite it.
`provision.yml` does that rewrite, and appends `sslmode=require` if Neon's string has no
`sslmode` of its own.

Migrations run from `fly.toml`'s `release_command`, so a deploy whose migration fails does
not replace the running version. Every lock a migration waits for is bounded by
`ALEMBIC_LOCK_TIMEOUT` (default `15s`; `0` waits forever): Postgres queues each later
reader of a table behind a waiting exclusive lock, so an unbounded wait behind one long
reader stalled every request touching that table. A release that fails with `lock timeout`
changed nothing; deploy again. Back up with the provider's tooling; the schema is small
and the heavy data lives in ion and R2.

Neon scales its compute to zero after five minutes with no queries, which an idle
deployment now gives it: the worker exits once it has been idle for `WORKER_IDLE_EXIT_S`
and the always-on API liveness probe does not query the database. See
[waking the worker](#waking-the-worker-and-letting-neon-sleep).

## Object storage and CORS — R2

Large assets never transit the API: the browser PUTs to presigned S3 multipart URLs and
CesiumJS reads tiles straight from the bucket. Both are cross-origin, so the bucket's CORS
configuration is part of the deployment, not an afterthought.

### The Modal token is a runtime credential, and lives on Fly

Worth stating plainly because the intuition points the wrong way: **the worker is what
calls Modal.** `app/worker/cloud.py` builds `ModalAdapter` and `spawn`s from the Fly
machine, at run time, so `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` are ordinary runtime
secrets alongside `DATABASE_URL` — not a build-time or CI credential. Modal's SDK reads
both straight from the environment, which is why there is no setting for them in
`app/config.py`.

Three credentials are involved and they point in different directions:

| Held by                      | What                                    | For                                                                        |
| ---------------------------- | --------------------------------------- | -------------------------------------------------------------------------- |
| **Fly secrets**              | `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` | the worker spawning a stage on Modal                                       |
| **Modal's own secret store** | `twin-object-storage` (the R2 pair)     | the GPU container fetching inputs and uploading outputs                    |
| GitHub Actions secrets       | the same Modal pair, optionally         | only so there is one place to type it — `provision.yml` forwards it to Fly |

`provision.yml` sets both halves or neither and fails if given one: half a pair is a
worker that starts and cannot authenticate.

**The client is an optional extra.** `modal` is not a dependency of `apps/api`;
`infra/api.Dockerfile` installs it with `--extra modal` because the worker needs it, and
a build that drops the flag produces an image that cannot dispatch. That is not a silent
failure: `Worker.from_settings` refuses to start when `WORKER_CLOUD_PROVIDERS` names a
provider whose client is missing, rather than claiming a capture and failing on it.

### Two buckets, one key scheme

**Making an R2 bucket readable makes the whole bucket readable.** Cloudflare's public
bucket feature "allows users to expose the contents of their R2 buckets directly to the
Internet"; there is no per-prefix scoping, and a custom domain has the identical property.
Run with one bucket and a public URL on it and every raw capture anyone uploads is
world-readable, along with every run's frames, logs and checkpoints. Keys carry UUIDs so
they are not enumerable _through the bucket_, but they are not secret: they are in the
database, in the Outputs view, and in the URLs the console renders. Nothing about the
deployment looks wrong — the globe works.

So production runs two buckets and one key scheme. A published object keeps the key it
already had, with the publish's generation added after the job id —
`runs/<job>/p<generation>/<stage>/…` (below) — and the bucket differs.

| Bucket                         | Holds                                                                                                                    | Public |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------ | ------ |
| `OBJECT_STORAGE_BUCKET`        | `captures/` (raw uploads) and `runs/` (frames, poses, logs, checkpoints, artifacts)                                      | no     |
| `OBJECT_STORAGE_PUBLIC_BUCKET` | what a run publishes (the packaged tileset, the thumbnail) and what `app.seed.publish` writes (`sites/`, `catalog.json`) | yes    |

Two paths put things in the public bucket, and they differ for a reason.
`app/seed/publish.py` writes `sites/` and `catalog.json` **straight there**, because those
exist only to be fetched by a browser and never hold anything else — and so does
`POST /sites/{id}/thumbnail`, at `sites/<site id>/thumbnail.<ext>`. (It used to write to the
private bucket while saving a URL on the public host, so every uploaded thumbnail 404'd once
there were two buckets.)
`app/worker/publish.py` **copies** a finished run's tileset and thumbnail across with a
server-side `CopyObject`, because a run produces those into the private bucket alongside
things that must stay there. A copy, not a move: the private bucket keeps the originals,
which are what the artifacts table and reconciliation read.

The copies go eight at a time, and `tileset.json` goes **last**, once every tile's copy has
returned, so a public `tileset.json` always means the files it names are there. A copy
that fails stops the publish before the root is copied, and the run registers no site
(as before). The first real 514-tile capture took about eight minutes to publish one copy
and one read-back at a time; against a fake store with a fixed 20 ms a request, the same
514 objects went from 21.4 s (1,029 requests) to 1.4 s (515). The artifact uploads before
it run eight at a time as well.

**Every publish writes a generation of its own** (`app/services/published.py`). A run's own
keys are not written once: a phone's Refine re-runs the _same_ job from `train`, and
`package` and `thumbnail` write the same tile names again with new geometry ("Retry from
this stage" does the same). Those keys used to be copied across unchanged while every
non-JSON key under `runs/` was served `immutable` for a year, so after a Refine browsers
and the edge kept the preview's tiles under the new, short-cached `tileset.json` —
geometry from two reconstructions in one scan — and a republish that failed half way had
already overwritten part of the live site. Now the copies go to
`runs/<job>/p<generation>/…`, the site's asset (and thumbnail, and coverage overlay) are
repointed there only once the whole tileset is in, and the live generation is never
written again: a republish that fails changes nothing a viewer sees, and leaves the site
as it was. The generation is a hash of the published objects' keys, sizes and ETags, so
publishing the same bytes again lands on the same keys (a retried `register` keeps the
browser's cache); without ETags it is random. What was attached beside the live tiles —
objects, a fill, a backfilled grid, the streamed LOD, a plant rig — is carried into the new
generation only where it still holds for the new splats, and what is not is flagged on the
asset ("Sidecars: one publisher", below).

`Cache-Control` follows from that, by one rule shared with the tile proxy
(`functions/r2/[[path]].js`, `outputs.cache_control_for`): a year and `immutable` for a
non-JSON key inside a generation, five minutes with a week of `stale-while-revalidate`
for everything else — JSON (backfill workflows used to rewrite `tileset.json` in place), `sites/`, the
run's own keys in the private bucket (uploaded with the short lifetime, because a Refine
rewrites them), and copies published before generations existed. Each copy is written
with the lifetime of the key it lands on, so a browser reading the public bucket's own
URL is told the same as one going through the proxy.

**Old generations stay.** A Refined or re-registered run leaves its previous generation
in the public bucket, unreferenced; nothing deletes it yet. Removing a generation no
site's asset or thumbnail URL names (`runs/<job>/p<generation>/`) is a safe cleanup, and
a follow-up — like the gap below, it is about the public bucket, which nothing walks.

One consequence worth stating plainly: **reconciliation does not see the public bucket.**
`app/services/reconcile.py` walks `captures/` and `runs/` in the private bucket, so a
published copy whose original is deleted stays served until something removes it too.
That is a known gap, not an oversight.

`r2.dev` is not the answer for the public bucket either. Cloudflare documents it as
rate-limited and "intended for non-production traffic", so connect a custom domain and
put it in `OBJECT_STORAGE_PUBLIC_URL`.

**CORS: one document per bucket.** A bucket has exactly **one** CORS configuration and
setting it replaces what was there, which is why a bucket in two roles needs its two rules
combined. After the split each bucket has one role and takes one document:

| File                         | Role                                                                        |
| ---------------------------- | --------------------------------------------------------------------------- |
| `infra/cors/upload.json`     | the **private** bucket: browser PUTs to presigned URLs                      |
| `infra/cors/tiles.json`      | the **public** bucket: CesiumJS reading `tileset.json` and `.glb`           |
| `infra/cors/production.json` | both rules in one document, for a deployment that still has a single bucket |
| `infra/cors/dev-minio.xml`   | both rules in one XML document, for the single dev bucket                   |

`ExposeHeaders: ["ETag"]` in the upload rule is load-bearing. Without it the browser reads
`etag === null` from each part's response and a multipart upload can never be completed.
`apps/api/tests/test_cors_rules.py` fails if it is dropped, if the XML and JSON documents
drift apart, or if `production.json` stops matching the two rules it combines.

Apply it — once per bucket, naming the document after a `--`:

```bash
AWS_ACCESS_KEY_ID=…  AWS_SECRET_ACCESS_KEY=… \
  infra/cors/apply-r2.sh <account-id> twin-assets https://twin.example.com -- upload.json
AWS_ACCESS_KEY_ID=…  AWS_SECRET_ACCESS_KEY=… \
  infra/cors/apply-r2.sh <account-id> twin-public https://twin.example.com -- tiles.json
```

With one bucket, omit the `--` and it applies `production.json`, which is both rules
combined. `provision.yml` runs the two-bucket form.

The script substitutes your real origin into the committed placeholder (so the origin never
has to be committed), applies the document with `aws s3api put-bucket-cors` against
`https://<account-id>.r2.cloudflarestorage.com` with `--region auto`, and then prints what
the bucket reports back. **Read that output.** It is the first time any of this meets a real
R2 API.

### Sidecars: one publisher

A scan's directory holds more than its tiles. Other steps add files beside them and declare
them on the root tile's `extras`, where the web finds them: the segmentation's
`instances.json` (+ `.emb`), a backfilled `collision.bin`, an inferred fill under
`inferred/<name>/`, PlayCanvas's streamed level of detail under `sog/`, a plant rig
(`rig.json`, `motion.json`, `plants.json`, named by the asset's `renderConfig.rigUrl`). The
GitHub workflows that make them (`publish-instances.yml`, `publish-fill.yml`,
`collision-backfill.yml`, `streamed-lod-backfill.yml`, `living-plants.yml`) used to write
them **in place**: read the live `tileset.json`, inject a key, write it back. That breaks
three ways — two runs at once drop each other's key; inside a generation, served
`immutable` for a year, a rewritten file is stale in every cache that holds it; and a worker
republish cuts a generation from the run's own outputs, which have none of them, so
objects, collision, fill and streamed LOD vanished from the live site.

So there is **one publisher: the API.** A workflow stages its files and asks the API to
attach them; the API cuts a new generation and repoints the asset. Nothing writes a
published directory in place any more.

**`POST /api/v1/assets/{asset_id}/sidecars`**, with `Authorization: Bearer
$API_WRITE_TOKEN`:

| Field           | Required | Meaning                                                                                                                                                                                                                                         |
| --------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `stagingPrefix` | yes      | `staging/assets/<asset id>/<token>/` in the **private** bucket (`OBJECT_STORAGE_BUCKET`); the token is letters, digits, `.`, `_`, `-` (a run id and attempt). Every object under it is attached.                                                |
| `basedOn`       | yes      | the tileset URL the files were computed against. Accepted when the asset's current tiles are those tiles — the same URL, or a later generation another attach cut from them; **409** after a republish.                                         |
| `files`         | no       | exactly the paths that must be staged; a partial upload is then a 422 instead of an attach.                                                                                                                                                     |
| `extras`        | no       | root `extras` keys to set, each replaced whole; `null` removes one, and the kind's files where none is staged. A list of `{uri, …}` entries (`inferredLayers`) is merged **by uri**, so send only your own entry. Every `uri` named must exist. |
| `rigUrl`        | no       | sets `renderConfig.rigUrl` in the same transaction as the new URL (`null` clears it) — the separate PATCH `living-plants.yml` made raced with everything else.                                                                                  |

The staged layout is the layout beside `tileset.json`: `staging/…/run-7/instances.json`
lands at `<new generation>/instances.json`, `staging/…/run-7/inferred/fixer/0.glb` at
`<new generation>/inferred/fixer/0.glb`. A staged file is refused (422, before anything is
copied) unless every path segment is plain (letters, digits, `.`, `_`, `-`, not starting
with `.`; at most six segments), its extension is one the tile proxy serves (`json`, `glb`,
`bin`, `emb`, `f32`, `u8`, `webp`), it is at most 1 GiB, and the attach holds at most 5,000
files and 8 GiB. It may not be `tileset.json` (the API writes that) or one of the scan's tiles,
and nothing under `objects/` or `fills/` (a split rewrites the scan's tiles; it is a new
tileset, not files beside one). `extras.gaussians` belongs to the tileset and cannot be set.

What the API does, holding the asset's row lock (`app/services/attach.py`):

1. lists the asset's current directory in the public bucket — a generation, or a **legacy
   prefix** published before generations (`runs/<job>/package/splat/`: the spool, pumpkin
   and camp scans, infra/modal/segment.py `SCANS`) — and refuses an asset that is not a
   run's tileset there (an ion asset, a seeded `sites/` scan: 409);
2. checks `basedOn` holds the same tiles (the tileset without its root extras, and every
   tile's size and ETag);
3. writes a **new** generation, `runs/<job>/p<generation>/…`: every current object — tiles
   and every sidecar already there — copied server side, eight at a time; the staged files
   beside them; and **last**, once every copy has returned, `tileset.json` with the merged
   root extras. Every object gets `Cache-Control: public, max-age=31536000, immutable`,
   `tileset.json` included: nothing ever writes a generation twice. What the request
   replaces is not copied:
   - a staged file under `inferred/<name>/` or `sog/` replaces that whole directory, so a
     smaller rebuild leaves no stale chunk; a staged file of any other kind replaces the
     kind's whole file set — a new `instances.json` alone leaves no old `instances.emb`
     behind. Stage a sibling again to keep it;
   - a kind's key set to `null`, with none of its files staged, takes its files with it;
   - a kind keyed by the ids of one the request replaces — `materials` and `telemetry`,
     when it stages an `instances` file or sets or removes `extras.instances` — is dropped,
     files and key, unless the request sends it too (docs/SCENE_OBJECTS.md, section 8);
4. moves the asset's URL to the new `tileset.json`, clears the asset's flags for the kinds it
   attached, flags each kind it dropped (as a republish does, with no `jobId`), commits, and
   deletes the staged files.

It answers with `url`, `previousUrl`, `generation`, `copied`, `staged`, `attached`,
`carried` and `dropped` (sidecar kinds), `removed` (the previous generation's paths the new
one lacks), the root `extras` keys now declared, and the asset. A failure before the commit
leaves the asset exactly as it was: the half-written generation is keys nothing points at,
and the staged files stay for a retry.

Every 409 says why in the Problem's `code` (an RFC 9457 extension member; other errors
have none), so a client branches on it rather than on the words of `detail`:

| `code`           | Means                                                                                                                                                                                                                                        | Do                                                     |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `tiles_changed`  | `basedOn` no longer holds the asset's tiles: a republish replaced them                                                                                                                                                                       | compute the files again on the asset's current tileset |
| `busy`           | another attach, or a worker's register, held the asset past the 60 s lock wait                                                                                                                                                               | retry                                                  |
| `not_attachable` | the asset cannot take an attach: not a run's 3D Tiles in the public bucket, its `tileset.json` missing or not a tileset, too many objects, one too large to copy, or a new generation whose tiles did not come out byte-identical (ADR 0013) | neither; fix the asset or the bucket                   |

**Serialised per asset.** The attach takes `SELECT … FOR UPDATE` on the asset, so a second
attach waits (up to 60 s, then 409 — retry) and builds on the first's generation; neither
loses the other's files. The lock is held across the copies — seconds for a thousand tiles
— with `idle_in_transaction_session_timeout` set to ten minutes for that transaction alone,
so a process that freezes holding it is cut off by the database rather than by TCP hours
later. The worker's `register` takes the same lock before it repoints: if an attach moved
the asset while the run was publishing, it publishes again on top of the attach's
generation (up to three times, then the run's tiles are withheld and the site is left as the
attaches made it).

**A republish carries what still holds** (`app/worker/carry.py`). Before copying, the worker
reads the live generation and decides each sidecar kind by what it depends on (the table is
docs/SCENE_OBJECTS.md, section 8): a kind bound to the splats' positions (objects, skins,
the rig) is carried when every new tile's position checksum — computed by the worker from
the run's own tiles, with the function the binding was written with — is one its binding
lists, so a re-pack with another spherical-harmonics degree keeps it; a kind bound to the
tiles' bytes (collision, view cones, the confidence grid, the height surface, `sog/`) is carried only when the new tiles are the very
same tiles; a kind keyed by instance ids (materials, telemetry) goes with `instances`; an inferred fill,
placed in the scan's frame with no splat indices, is always carried; a kind the run makes
itself (the packer's `collision.bin`, `viewcones.bin`, `confidence.bin`, `surface.bin`) is replaced by the run's. Every
dropped kind becomes a flag on the asset — `sidecarFlags` in every asset response, e.g.
`{"kind": "instances", "action": "Objects need re-segmenting", "reason": …, "jobId": …}` —
and a warning in the worker's log; attaching that kind again clears it. With one bucket
nothing can be carried (a run's tileset is its own keys), so everything is dropped and
flagged.

**What a run provides is only what this attempt wrote.** A Refine re-runs the same job, and
its `package` uploads into the same `runs/<job>/<stage>/splat/` in the private bucket as the
first attempt did. The worker now removes whatever is under that prefix and not in the
upload (`outputs._prune`): a `collision.bin` the first packer wrote and the second did not
would otherwise have been published beside the new tiles and read by the carry plan as the
new run's own grid, replacing the live one.

**The workflows' side: one script.** The five workflows that publish beside the tiles —
`publish-instances.yml`, `publish-fill.yml`, `collision-backfill.yml`,
`streamed-lod-backfill.yml`, `living-plants.yml` — all go through
`tools/captures/attach_sidecars.py`, and none of them writes the public bucket or a
`tileset.json` any more. The build job resolves the asset's **current** tileset
(`attach_sidecars.py resolve`: `GET /api/v1/assets/{id}`), checks its files against it, and
writes the request beside them as `attach.json` (`attach_sidecars.py manifest`), kept in the
review artifact. The publish job runs `attach_sidecars.py attach <dir>`: it uploads the files
with the R2 pair to `staging/assets/<asset id>/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT/` in the
private bucket (clearing anything a failed earlier try left under that prefix), POSTs the
request, retries a 409 whose `code` is `busy`, and ends with exit status 3 on one whose
`code` is `tiles_changed` — run the workflow again on the asset's current tiles — and with
exit status 1 and the API's own `detail` on any other refusal. By hand, the same request is:

```bash
PREFIX="staging/assets/$ASSET_ID/$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT/"
curl --fail-with-body -sS -X POST "$TWIN_API_URL/api/v1/assets/$ASSET_ID/sidecars" \
  -H "Authorization: Bearer $API_WRITE_TOKEN" -H "Content-Type: application/json" \
  -d "$(jq -n --arg prefix "$PREFIX" --arg base "$BASED_ON" --slurpfile extras extras.json \
        '{stagingPrefix: $prefix, basedOn: $base, extras: $extras[0]}')"
```

What each workflow stages and sends is in docs/SCENE_OBJECTS.md, section 8. What their
publish jobs read:

| Name                    | Kind     | Read by                                                               | For                                                                                                  |
| ----------------------- | -------- | --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `API_WRITE_TOKEN`       | secret   | all five; fill.yml and publish-fill's build read fill targets with it | the attach is a write                                                                                |
| `CLOUDFLARE_ACCOUNT_ID` | secret   | all five                                                              | the R2 endpoint, `https://<id>.r2.cloudflarestorage.com`                                             |
| `R2_ACCESS_KEY_ID`      | secret   | all five                                                              | staging in the private bucket                                                                        |
| `R2_SECRET_ACCESS_KEY`  | secret   | all five                                                              | its other half                                                                                       |
| `R2_BUCKET`             | variable | all five (default `twin-assets`)                                      | the **private** bucket the API reads `staging/` from                                                 |
| `TWIN_API_URL`          | variable | all five, and fill.yml (default `https://twin-api.fly.dev`)           | the API the asset is read from and the attach is sent to; fill.yml fetches fill targets only from it |
| `SCAN_ASSET_IDS`        | variable | publish-instances, publish-fill                                       | which asset each scan of infra/modal/segment.py `SCANS` is                                           |

None of them needs the public bucket's name or URL any more. They still use the repository's
one R2 pair, which can write the public bucket too; a pair scoped to the private bucket alone
would do for all five, but it would have to live under other secret names, because
`R2_ACCESS_KEY_ID` is also what provisioning gives the API (below).

**`SCAN_ASSET_IDS`: what the owner fills in.** publish-instances and publish-fill name a scan
the way segment.yml and fill.yml do (`spool`, `pumpkin`, `camp`: infra/modal/segment.py
`SCANS`, legacy public URLs), but an attach is to an **asset**, and asset ids are random
UUIDs the production database made, not knowable from the repository (the seed data has no
run scans). Set the repository variable to a JSON object naming the three:

```bash
curl -s "$TWIN_API_URL/api/v1/assets" | jq '[.[] | select(.source.url? // "" |
  test("/runs/(8e1cc115-cb80-4af2-81fc-dccaf6b65891|430c1932-5b6a-47b1-bb71-bb7fa2fec86b|50c25673-0940-4574-9b96-0b21362f83ca)/"))
  | {id, name, url: .source.url}]'
# then, in Settings → Secrets and variables → Actions → Variables:
#   SCAN_ASSET_IDS = {"spool": "<id>", "pumpkin": "<id>", "camp": "<id>"}
```

Until it is set, `attach_sidecars.py resolve --scan` finds a scan's asset by its run — the
one gaussian-splat asset whose tileset is under `runs/<job>/` of the scan's legacy URL — and
says so in the log; no match, or more than one, is a refusal that names the variable. The
other three workflows take the asset from the capture (collision-backfill, living-plants:
`fetch_capture.py`) or as their input (streamed-lod-backfill: `asset=<uuid>`).

**Split objects are not attached.** `split_objects.py` rewrites the scan's own tiles, so a
split is a new tileset, not files beside one; fill.yml's `split:<scan>` jobs only keep it in
their artifact for review, nothing publishes it, and the attach refuses `objects/`, `fills/`,
`extras.objects` and `extras.split`. Publishing a split needs a replace-tiles publish
(docs/SCENE_OBJECTS.md, section 8), left until a split is wanted on the live site.

**Two operator steps.** A lifecycle rule that expires `staging/` in the private bucket after
a week, for attaches that failed and were never retried:

```bash
aws s3api put-bucket-lifecycle-configuration --bucket twin-assets \
  --endpoint-url https://<account-id>.r2.cloudflarestorage.com --region auto \
  --lifecycle-configuration '{"Rules":[{"ID":"staging","Status":"Enabled","Filter":{"Prefix":"staging/"},"Expiration":{"Days":7}}]}'
```

And migration 0009 (`assets.sidecar_flags`), which `release_command` applies on deploy.

`Cache-Control`, once more: an attach writes its whole generation immutable, JSON included,
and since every workflow goes through it nothing writes a generation twice — so the tile
proxy now serves every non-JSON key inside a generation for a year, sidecars too
(`collision.bin`, `instances.emb`, `sog/`, `inferred/…`; it used to keep those short, when
backfills rewrote them in place). A legacy prefix (`runs/<job>/package/splat/`, written in
place for years) is outside any generation and stays short. The worker's own publish still
writes a generation's JSON with the short lifetime, and the proxy still serves JSON short
whatever the object says; that is only slower than it needs to be, never wrong, and the two
can move to immutable together.

### Narrowing the credentials: operator steps

Two credentials are broader than they need to be today. Neither is a code change — the
runtime configuration is deliberately left as it is — so these are steps for whoever holds
the accounts, in the order to take them.

**One R2 key pair does three jobs.** `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` become the
API's and the worker's `OBJECT_STORAGE_*` pair on Fly, _and_ `modal.yml` copies the same
pair into the Modal secret `twin-object-storage` for the GPU container. They need different
things:

| Who                   | Needs                                                                                                   |
| --------------------- | ------------------------------------------------------------------------------------------------------- |
| API and worker (Fly)  | Object Read & Write on the **private** bucket, and on the **public** one (publishing is a `CopyObject`) |
| GPU container (Modal) | Object Read & Write on the **private** bucket only: inputs in, `runs/<id>/` out                         |

So a leak from Modal's side today is write access to the bucket the world reads. To split it:

1. R2 → Manage API tokens → Create API token: **Object Read & Write**, "Specify bucket(s)" →
   the **private** bucket only (`R2_BUCKET`, `twin-assets` by default). Note the pair.
2. Replace the Modal secret with it — from a file, so the values are not on a command line:
   write `OBJECT_STORAGE_ENDPOINT_URL`, `OBJECT_STORAGE_ACCESS_KEY`,
   `OBJECT_STORAGE_SECRET_KEY`, `OBJECT_STORAGE_BUCKET` and `OBJECT_STORAGE_REGION=auto` as a
   JSON object and run `modal secret create twin-object-storage --force --from-json <file>`.
   Delete the file. **Re-running `modal.yml` puts the broad pair back** (it builds the
   secret from `R2_ACCESS_KEY_ID`), so repeat this step after any run of it.
3. Make sure the repository's pair — the one Fly gets — is scoped to **exactly the two
   buckets** (`R2_BUCKET` and `R2_PUBLIC_BUCKET`) and nothing else on the account. If it
   was minted for "all buckets", mint a two-bucket token, put it in `R2_ACCESS_KEY_ID` /
   `R2_SECRET_ACCESS_KEY`, and re-run **Provision** (it re-sets the Fly secrets).
4. Revoke the old token in R2 → Manage API tokens once uploads, a Lane 2 run and a publish
   have all worked on the new ones.

**The phone key's hash is in `fly.toml`.** A salted PBKDF2 hash, 200,000 rounds, of a key of
about 59 bits — not the key, and slow to attack — but it is in a public repository, where an
offline guesser has all the time it likes and the API's rate limit does not apply. To take
it out of the repository:

1. Move the existing hash into Fly secret `API_PHONE_KEY_HASH`, preserving its value
   so current phones keep working. Use single quotes in the shell because hashes contain `$`.
2. Delete the `API_PHONE_KEY_HASH` line from `fly.toml`'s `[env]` in the same deployment,
   so a later deploy cannot restore an obsolete value.
3. For future rotation, append a hash instead of replacing the existing one. The
   [iPhone deployment instructions](#iphone-app--testflight-optional) describe the stdin
   hash helper and the GitHub secret for new builds. Retire an old hash only after its
   phones/builds have moved to a current key.

### MinIO, for development

`pnpm infra:up` applies `dev-minio.xml` automatically via the `minio-init` one-shot. By
hand, or against a MinIO you run elsewhere:

```bash
mc alias set local http://localhost:9000 twin twin-secret
mc cors set local/twin-assets infra/cors/dev-minio.xml   # mc takes XML, not JSON
```

If your `mc` predates the `cors` subcommand (added in 2024), use the S3 API instead — it is
the same call the AWS CLI makes:

```bash
python - <<'PY'
import boto3, json
boto3.client(
    "s3",
    endpoint_url="http://localhost:9000",
    aws_access_key_id="twin",
    aws_secret_access_key="twin-secret",
    region_name="us-east-1",
).put_bucket_cors(
    Bucket="twin-assets",
    CORSConfiguration={"CORSRules": json.load(open("infra/cors/upload.json"))["CORSRules"]},
)
PY
```

### Two R2 specifics, both of which apply to presigning as much as to CORS

- **Presigning happens on the S3 API domain; public reads come from the public domain.**
  That is why `OBJECT_STORAGE_ENDPOINT_URL` and `OBJECT_STORAGE_PUBLIC_URL` are separate
  settings. Get this wrong and uploads work while every tile 404s, or the reverse — which
  is the last check `provision.yml` runs, and the only one that catches it.
- **R2 wants `region="auto"`.** `fly.toml` sets `OBJECT_STORAGE_REGION=auto` for you.

### The public URL, and what enabling it costs

`provision.yml` enables R2's **free managed public URL** — the `*.r2.dev` development URL —
rather than connecting a custom domain, and this is a deliberate trade with two sides.

What it buys: no DNS record, and one fewer name to keep in step. The Pages origin,
`API_CORS_ORIGINS`, the bucket's CORS rule and the ion token's allow-list all have to
agree already; a custom tiles domain would be a fifth name with no automation behind it.
The `r2.dev` URL is handed back by the API that enables it, so it can be _computed_ rather
than agreed.

What it costs, and neither of these is small:

- **It makes the whole bucket world-readable, including `captures/`.** That prefix is where
  browser uploads land. Keys contain UUIDs, so they are not enumerable through the bucket
  itself, but they are not secret either: anyone who has a key has the bytes. The same is
  true of a custom domain on a public bucket — public is public — so the fix is not a
  domain but a second, private bucket for uploads, or a Worker in front that signs reads.
  That is not built. If your captures are sensitive, do not deploy this as it stands.
- **`r2.dev` is rate-limited by Cloudflare and is not intended for production traffic.**
  It is fine for one person looking at their own captures; it is not a CDN.

**The custom-domain path**, when you want it: connect the domain under R2 → your bucket →
Settings → Public access, then set the `R2_PUBLIC_URL` repository variable to it (e.g.
`https://tiles.example.com`). `provision.yml` then stops touching the managed URL
altogether and uses yours everywhere — Fly secret, seeded tileset URLs, offline catalog.
Re-run it and re-run **Deploy** so the rebuilt bundle points at the new catalog.

> **Still unverified, and deliberately flagged as such.** It has been reported that R2
> rejects a narrow `AllowedHeaders: ["content-type"]` rule and requires `["*"]`. C1 was
> meant to check that against the real thing and **could not**: `developers.cloudflare.com`
> is unreachable from this environment and there is no R2 account to try it against. The
> claim rests on an assertion, not on evidence. The committed documents use `["*"]`, which
> is accepted either way, so nothing depends on the answer — but do not repeat the claim as
> fact. What _is_ established is that the narrow form is shape-valid to botocore, so nothing
> in CI or in the test suite would catch R2 rejecting it: it would first fail at deploy.
> `apply-r2.sh` prints the bucket's own `get-bucket-cors` afterwards so that whoever runs it
> first can correct this note.

### Presigned URLs are SigV4, explicitly

`S3Storage` passes `signature_version="s3v4"` explicitly. This is not redundant: with the
default, botocore's `_default_s3_presign_to_sigv2` makes `generate_presigned_url` emit
**SigV2** for every region except `auto`, while `client.meta.config.signature_version` still
reports `s3v4`. MinIO in dev (`us-east-1`) would have presigned SigV2 while R2 in production
(`auto`) presigned SigV4 — a dev/prod split no configuration inspection can see. The tests
assert on the emitted URL string for that reason, and CI runs them against a real MinIO.

### Publishing tiles, and what the console does when the API is down

**The image contains no `data/tiles`.** The API's `/api/v1/tiles` static mount is
development-only and production disables it outright. Publish the tiles once, from a
checkout that has them:

```bash
cd apps/api && uv run python -m app.seed.publish
```

That uploads `data/tiles/<slug>/**` to `sites/<slug>/**` in the bucket and writes
`catalog.json` beside it. Re-run it with `--catalog-only` after registering a pipeline run,
so the offline catalog keeps up.

Two objects in the bucket matter to the browser rather than to the API:

- **`sites/<slug>/**`** — a capture's 3D Tiles, fetched directly by CesiumJS. Needs the read
  rule (`GET`/`HEAD`, `Accept-Ranges` exposed) and public read access, or a signed-URL
  worker in front.
- **`catalog.json`** — every site, in the shape `GET /api/v1/sites/{id}` returns. The web app
  fetches it only after a catalog request has actually failed; it is what
  `VITE_OFFLINE_CATALOG_URL` points at.

That second one is what "offline" means now. Capture tiles used to be a static mount on the
API, so an unreachable API meant unreachable tiles. The bytes now sit behind a host that does
not go down with the API — but _which_ captures exist is a database fact, and the database is
the thing that is unreachable. Publishing `catalog.json` is what makes that fact readable
without the API. Every write form stays disabled in that state: an offline capture is
readable, never editable.

## Provisioning and deploying from GitHub Actions

Two workflows, both **`workflow_dispatch` only** and neither of them on `push`. They need
credentials that do not exist in this repository, and a `push` trigger would paint every
commit on main red for want of a secret and teach everyone to ignore the badge.

| Workflow                          | What it does                                                          |
| --------------------------------- | --------------------------------------------------------------------- |
| `.github/workflows/provision.yml` | creates the infrastructure, then calls `deploy.yml`, then verifies it |
| `.github/workflows/deploy.yml`    | builds and deploys the API, the worker and the web bundle             |
| `.github/workflows/modal.yml`     | deploys the GPU app and proves it with a small training run           |

`modal.yml` is the exception to "dispatch only", narrowly: it also runs on a push to
`living-models` that touches `infra/modal/**` or the pipeline code the GPU
container carries, because `workflow_dispatch` only works for a workflow file that is on
the default branch and this one is not yet. See [GPU training — Modal](#gpu-training--modal).

`provision.yml` exists because of an asymmetry that was measured rather than assumed:
**every provider API is unreachable from the development environment this was written in —
`api.cloudflare.com`, `api.fly.io`, `api.neon.tech`, `registry.fly.io` all fail to connect —
and all of them are reachable from a GitHub Actions runner.** So anything a token can do,
CI can do, and what is left for a person is the part that genuinely needs one: creating
accounts, minting tokens, pasting them into repository secrets. Everything downstream of a
token is a dispatch.

It runs four jobs, in order:

1. **infra** — the Neon project and PostGIS; the R2 bucket, its public URL and its CORS
   document; the Pages project; the Fly app, the worker's volume and every Fly secret. One
   job rather than four, because the values that pass between those steps are secret and a
   job output is neither masked nor scoped. Nothing secret crosses a job boundary in that
   file; the jobs below re-derive the connection string from `NEON_API_KEY`.
2. **deploy** — `deploy.yml`, _called_ (`workflow_call`), not copied. There is one
   description of how this project is deployed and it stays in one file.
3. **seed** — `python -m app.seed` and `python -m app.seed.publish`, on the runner rather
   than over `fly ssh console`: publishing copies `data/tiles/<slug>/**` into the bucket and
   the deployed image deliberately carries no `data/tiles`. The checkout does.
4. **verify** — health, then the recipe catalogue, then a real upload through the presigned
   path. See [what it checks, and why in that order](#what-verification-actually-checks).

Two inputs: `dry_run` (say what exists and what would be created, create nothing) and
`deploy` (chain into the deploy and the checks; on by default).

Names are not repeated: the Fly app, its region, the worker's volume and its size are read
out of `fly.toml`, and the Pages project out of `wrangler.toml`, so provisioning cannot
drift from what `fly deploy` and `wrangler pages deploy` will look for.

`deploy.yml` on its own is unchanged — dispatch it from the Actions tab choosing
`everything`, `api` or `web` — except that it now also accepts a `workflow_call` with two
optional URL inputs, which is how provisioning hands it values a dispatch would have to be
told. Neither workflow uses a third-party action: flyctl comes from Fly's own installer,
wrangler from npm.

CI parses both workflows (on a pull request that touches `.github/` or
this document) and fails if either one names a secret or a variable that this
document does not, or if either one grows a `push` trigger.

### Secrets

Repository → Settings → Secrets and variables → Actions → **Secrets**.

| Name                           | Required             | What to put in it                                                                                |
| ------------------------------ | -------------------- | ------------------------------------------------------------------------------------------------ |
| `NEON_API_KEY`                 | yes                  | a Neon API key (see the scopes below)                                                            |
| `CLOUDFLARE_API_TOKEN`         | yes                  | a custom Cloudflare token, two permissions                                                       |
| `CLOUDFLARE_ACCOUNT_ID`        | yes                  | the 32-hex id in your Cloudflare dashboard URL                                                   |
| `R2_ACCESS_KEY_ID`             | yes                  | the R2 **S3** access key id — a different credential from the token above                        |
| `R2_SECRET_ACCESS_KEY`         | yes                  | its secret                                                                                       |
| `FLY_API_TOKEN`                | yes                  | an **org-scoped** Fly token                                                                      |
| `API_WRITE_TOKEN`              | yes                  | `openssl rand -hex 32`, generated by you and kept                                                |
| `VITE_CESIUM_ION_ACCESS_TOKEN` | strongly recommended | the browser ion token; without it the globe has no ion terrain or imagery                        |
| `CESIUM_ION_SERVER_TOKEN`      | no                   | `assets:read`, for server-side asset monitoring. Never a `VITE_` variable                        |
| `ANTHROPIC_API_KEY`            | no                   | without it the plan drafter is rule-based and says so                                            |
| `MODAL_TOKEN_ID`               | GPU only             | `modal token new`. Forwarded to Fly, because the worker is what dispatches                       |
| `MODAL_TOKEN_SECRET`           | GPU only             | its other half; provisioning refuses one without the other                                       |
| `STRIPE_SECRET_KEY`            | no                   | Stripe's secret key for the drone deposit on the home page; without it the checkout is a preview |

`API_WRITE_TOKEN` is the one secret this could have generated and deliberately does not.
Every write the console and the worker make carries it, a Fly secret cannot be read back,
and a value printed into a log to tell you what it is would not be a secret any more. So
you make it and you keep it.

`API_HANDOFF_SECRET` is the opposite case and is the **only** value provisioning generates:
nobody needs to read it, it only has to be the same on every process. It is generated once,
when `fly secrets list` shows the app does not have it, and left alone afterwards —
regenerating it every run would invalidate every outstanding phone-handoff link.

### Variables

Repository → Settings → Secrets and variables → Actions → **Variables**. Every one of these
is optional; the default is in the right-hand column.

| Name                         | Default                    | What it is for                                                                                |
| ---------------------------- | -------------------------- | --------------------------------------------------------------------------------------------- |
| `VITE_API_BASE_URL`          | _(passed in)_              | the API origin the bundle is built against                                                    |
| `VITE_OFFLINE_CATALOG_URL`   | _(passed in)_              | `catalog.json`'s public URL                                                                   |
| `VITE_ENABLE_PHOTOREALISTIC` | on                         | `false` unless your ion token has Google access and you accept the terms                      |
| `R2_BUCKET`                  | `twin-assets`              | the bucket's name                                                                             |
| `R2_PUBLIC_BUCKET`           | `<R2_BUCKET>-public`       | the **only** bucket made public; it must differ from `R2_BUCKET`                              |
| `R2_PUBLIC_URL`              | the `r2.dev` URL           | the public bucket's URL; set it to a custom domain to take the managed one out of the picture |
| `WEB_BASE_URL`               | the `pages.dev` URL        | set it to a custom domain on the Pages project                                                |
| `NEON_PROJECT_NAME`          | `hexapod-twin`             | which Neon project to find or create                                                          |
| `NEON_REGION_ID`             | `aws-us-east-1`            | Neon's name for the region `fly.toml`'s `primary_region` is in                                |
| `FLY_ORG`                    | `personal`                 | the Fly organization to create the app in                                                     |
| `STRIPE_PUBLISHABLE_KEY`     | _(preview)_                | Stripe's public key (`pk_test_…` or `pk_live_…`), from the same mode as `STRIPE_SECRET_KEY`   |
| `TWIN_API_URL`               | `https://twin-api.fly.dev` | the API the five sidecar workflows read an asset from and attach through                      |
| `SCAN_ASSET_IDS`             | _(found by run)_           | `{"spool": "<asset id>", …}`: which asset each segmented scan is ("Sidecars: one publisher")  |

The first two are marked _(passed in)_ because `provision.yml` computes them and hands them
to `deploy.yml` directly — a provisioned first deploy needs no variables set at all. A
**standalone** `deploy.yml` dispatch has nothing to hand it those values, so set them once
provisioning has told you what they are; the provision run's job summary prints both, ready
to copy.

### What verification actually checks

In this order, because it is the order that catches things:

1. **`/api/v1/health`** — the app boots and its database answers. A `false` database here is
   a wrong `DATABASE_URL` or a PostGIS that never got enabled.
2. **`/api/v1/recipes`** — the deployed image carries `tools/pipeline`. A 404 is a lost
   `COPY`, and CI's `image` job catches the same thing against a locally built image.
3. **a real CORS preflight** against a real presigned URL — `OPTIONS` with the Pages origin,
   asserting both `Access-Control-Allow-Origin` and, separately,
   `Access-Control-Expose-Headers: ETag`.
4. **a real upload** — register a file, `PUT` the bytes to the presigned URL, read the
   `ETag` off the response, send it to `/complete`.
5. **a public read** of the object just uploaded, at `OBJECT_STORAGE_PUBLIC_URL`.

Three, four and five are last and they are the load-bearing ones: they are the only checks
that exercise presigning, the bucket's CORS document and the endpoint/public-URL pair
_together_. Nothing earlier catches a missing `ExposeHeaders: ["ETag"]`, and neither does the
`PUT` on its own — curl is not bound by CORS, so the upload succeeds on a bucket whose rules
are wrong. What fails without that header is a **browser's** ability to read the `ETag` it
must send back to `/complete`, which is why step 3 asks for the preflight explicitly instead
of inferring it from step 4 passing. Step 5 is the one that catches an endpoint and a public
URL belonging to different buckets or different accounts.

Verification leaves one capture named `Provisioning check <run id>` and one small text
object in the bucket behind. Deleting them is a console job; leaving them is harmless.

### Seeding the demo Land

`.github/workflows/seed-land.yml` saves Oak Bench Ranch as a Land in production's pilot
workspace: `python -m app.seed.demo_land`, which writes the Land `demo-land/demo-ranch` (id
`b1cc807c-652c-574a-8a56-caef5599b71c`) and its fence, creek and woodland features. It is
idempotent by stable ids: a rerun creates nothing new and brings what changed back to
`demo_ranch.json` as new revisions. Provisioning does not run it; Land stays opt-in.

Actions → **Seed Land · Oak Bench Ranch** → Run workflow, with `confirm` set to
`seed-production` (anything else fails before flyctl is installed). Leave `research` off
unless you want the Land's overview queued too: that is one paid AI research run, which the
`research` process group picks up.

Don't run it during a deploy; the workflow refuses. Its second step fails if a **Deploy** or
**Provision** run (provision calls deploy) is queued or in progress, because a deploy replaces
the API machine and migrates the schema under it.

The job picks a started machine in the `app` process group of the app `fly.toml` names, and
runs `cd /app && /app/.venv/bin/python -m app.seed.demo_land` there as `api` through
`flyctl ssh console`, calling the venv's python by full path as `deploy.yml` does. Unlike provision's seed, this one runs on the machine, not the runner:
it reads only `demo_ranch.json`, which the image carries, and so uses the deployed code and
the app's own database without the runner ever holding `DATABASE_URL`. Fly injects an app's
secrets into the machine's environment at boot, and SSH sessions inherit that environment
(Fly's own guides run `fly ssh console -C "/rails/bin/rails db:migrate"` and
`printenv RAILS_MASTER_KEY` this way). The command checks for `DATABASE_URL` before it
seeds anyway. If the session lacks it, the command lists the variable names it does have
(names only, never values) and stops with exit 3, rather than trying the settings' localhost
default. The step passes only if the output ends in `SEED-LAND-OK`, which the command prints
only after the seed exits 0. flyctl's own exit code is not trusted to carry the remote one.

It needs only `FLY_API_TOKEN`, the same secret as `deploy.yml`. The deploy check uses the
run's own token, with `actions: read`. The job summary prints whether the seed succeeded,
whether a research overview was queued, the seed's output, the Land id and the rollback. The
rollback deletes the Land and, by cascade, its features and anything attached to it:

```sh
curl -fsS -X DELETE -H "Authorization: Bearer $API_WRITE_TOKEN" \
  https://twin-api.fly.dev/api/v1/land/b1cc807c-652c-574a-8a56-caef5599b71c
```

### Re-process a capture

Actions tab → **Process capture** → **Run workflow** (`.github/workflows/process-capture.yml`).
Enter the `capture_id` UUID and choose `recipe`: `photo-reconstruct` (default) or
`splat-ingest`. Run with `dry_run` checked first to read the capture's slug, kind and
status without queueing anything. Then dispatch again with `dry_run` unchecked (its
default) to queue one job using the repository secret `API_WRITE_TOKEN`.

- Pumpkin: `510d624e-dad2-4b7b-966b-357c4447af02`
- Spool: `87d772f0-92c9-49be-8570-3c830425d3a3`

The API origin is the repository variable `VITE_API_BASE_URL`, falling back to the app
in `fly.toml` (`https://twin-api.fly.dev`). Like the API, the workflow requires at least
one completed upload and refuses a capture with a `not-started` or `in-progress` job;
the capture's own status is informational. Runs for the same capture share a concurrency
group and do not cancel an in-progress workflow.

The run summary records the capture, recipe and job id, with public GET URLs:
`/api/v1/captures/{capture_id}` for capture details and job history,
`/api/v1/jobs?captureId={capture_id}` for jobs filtered to this capture,
`/api/v1/jobs/{job_id}` for status and steps, and
`/api/v1/jobs/{job_id}/steps/{step_id}/log` for a step's log. Workflow success means the
job was queued; follow those endpoints to see processing finish. If the POST fails or
times out, check the capture's job history before dispatching again: it may have queued
a job even if the response was lost. Only a manual dispatch triggers this workflow.

### Production corrections

`.github/workflows/production-corrections.yml` runs a one-time data correction on an API
machine over `flyctl ssh console`, as the Land seed runs: the deployed code, the app's own
`DATABASE_URL`, and no database credential on the runner. Two exist, both written after the
first real iPhone captures (2026-10-22) showed what a re-run of an older capture leaves
behind:

| `correction`          | Runs                                        | `ids`  | Fixes                                                                                                                                              |
| --------------------- | ------------------------------------------- | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `redate-epochs`       | `python -m app.scripts.redate_epochs`       | epochs | an epoch still dated by its upload (`created`) after a later run read the video's own clock                                                        |
| `fit-site-boundaries` | `python -m app.scripts.fit_site_boundaries` | sites  | a boundary registration only ever grew, so it still covers what a first run's background floaters drew (Spool: 2,361 m² around a 3.7 × 3.9 m scan) |

Use one when a capture registered before the matching fix (#91, #93) shows the old date or
the old boundary; a capture re-run since is already right. Run it twice:

1. Actions → **Production corrections** → Run workflow: pick the correction, put the ids in
   `ids` (space-separated), leave `apply` off. The job summary lists what would change:
   each epoch's old and new date, or each site's area and centroid before and after.
2. If that list is right, run it again with `apply` ticked and `confirm` set to
   `correct-production`. Anything else fails before flyctl is installed.

The ids are required: it never runs on everything. A boundary somebody drew by hand before
migration 0038 can look exactly like one registration drew (DATA_MODEL.md, sites), so name
the sites. Both commands are idempotent, so a second apply changes nothing. They refuse to
start while a deploy is queued or running. Success is the command exiting 0, read off a
marker the machine prints only then. **Rollback:** the apply run's summary prints what each
correction replaced in full: an epoch's old date and source, a site's old boundary and
centroid as WKT. Nothing is deleted.

`repaint-models` (`ids`: places) takes the orange patches out of finished models built
before 2026-12-27, when the build started colouring surfaces no photo saw. It repairs the
published file, so it needs no rebuild and no GPU, and writes it as a new version; the old
one is kept. The painting runs on Modal (`paint_model` in `infra/modal/app.py`, 2 CPU cores), so
deploy Modal before the API; this machine only reads the model and stores the result.
On the machine itself, without `--place`, `python -m app.scripts.repaint_models` lists every
place's models that need it.

`cut-models` (`ids`: places) gives finished models built before builds made detail blocks those
blocks, from the published file: viewers then load the model in parts. The cutting runs on Modal
(`cut_model` in `infra/modal/app.py`, 8 CPU cores, minutes for a large room), so deploy Modal
first, then the API and the website. No level changes, and a model that has its blocks is left
alone. **Rollback:** the same run with `undo` ticked takes the blocks off those places again, also
those a build made.

`realign-scan` (`ids`: scans) lines a finished scan up with its place's other scans again,
for one whose build ran out of time to. The dry run prints how each comparison came out; with
`apply` it moves the scan and prints the batch that undoes it.

`rebuild-scan` (`ids`: scans) builds a finished scan's model again with the recipe as it is
live, as a new version in its place. With `apply` it queues a paid build (about $1.50 for a
scan of 280 photos). The model shown stays until the new one is done, and stays for good when
the new one covers much less of the room. **Rollback:** `show-model` (`ids`: builds) with the
earlier build's id shows that model again and deletes nothing. Its dry run says whether the
files can still be read: run it before the rebuild, and keep the id.

`fill-photos` (`ids`: scans) adds the photos a scan lost while it was recorded, from its upload,
then lines it up again. Builds do this by themselves since 2026-12-30; this is for older scans.
CPU only. `python -m app.scripts.fullres_photo --undo` takes the photos out again.

`offload-previews` (`ids`: places) moves those places' finished models from the database to
object storage (see "Finished models in R2" above; `PREVIEW_OFFLOAD` must be on). Each file is
read back and compared before its row is emptied, and every run, dry or not, ends by reading
all of the named places' moved models back whole. Take a database backup first: nothing here
puts a model back in its row, and later database backups do not contain the moved models.

`photo-poses` (`ids`: builds, the `photo-mesh` job ids) gives scans built before migration 0091
the corrected positions of their photos, from the files the build kept and two small files read
out of the scan's archive. It prints counts only. A build that already has rows is left alone.
**Rollback:** the same run with `undo` ticked removes all of that build's rows, and its photos
use the phone's own positions again.

`delete-request` (`ids`: one scan request) deletes that request and its video for good, when the
person who sent it asks. Daily database backups hold the row until they age out.

`sync-organizations` (no `ids`) matches every sign-in with its owner, right before Teams is switched
on ([steps](ACCOUNTS_GO_LIVE.md)). It prints counts only, and the release ignores the rows while
Teams is off.

### Re-queue uploaded iPhone bundles after the pose fix

After deploying both the API/worker image and the pipeline's remote pose code,
run `app.scripts.requeue_jobs` on the **app** machine as the `api` user, following
the SSH pattern used by `production-corrections.yml`. This is an operator command,
never part of deploy, and has not been run as part of this change. It uses the
machine's existing `DATABASE_URL` and worker-wake credentials; no write token or
new secret is needed, and the operator needs the existing Fly SSH access.

Resolve the complete capture UUIDs from `GET /api/v1/captures` after deploy.
The affected IDs reported on 2026-11-22 start with `64d1b48c`, `38f15aee`,
`28584764`, `1bf46eaa`, and `ac6fe65b`; prefixes are not accepted by the script.
Choose the running `app` machine, then run the dry run in its SSH session:

```bash
fly ssh console -a twin-api --machine APP_MACHINE_ID --user api
cd /app
/app/.venv/bin/python -m app.scripts.requeue_jobs --capture FULL_CAPTURE_UUID --capture ANOTHER_FULL_UUID
```

Or, without Fly SSH access: Actions → **Production corrections** with `requeue-jobs` and the
full capture ids (dry run first; then `apply` with confirm `correct-production`).

Repeat the Python command with `--apply` after checking its capture/job list.
A dry run writes nothing and never wakes workers. Apply creates a fresh
`photo-reconstruct` job with `capture_bundle: true` on normalize and pose, commits
it, then uses the existing worker wake service. It refuses non-bundle captures,
incomplete/multiple archives and captures with another queued/running job.
Existing failed jobs and their attempt history remain unchanged.

The fixed correction identity `hex-capture-arkit-pose-v1` derives one stable job
UUID per capture. Repeating apply returns that job even after it finishes or
fails, so a lost SSH response cannot queue duplicate training. Use the normal
job retry route for a failed correction job; this command never resets attempts.
Each capture commits independently: if a later ID fails, earlier jobs stay queued
and the batch can safely be repeated. Repeating apply also retries the wake for
an active correction job. Applying can incur the usual reconstruction cost.
Success ends with `REQUEUE-JOBS-OK`; inspect the returned jobs for their subsequent
normalize, pose and training results. Local synthetic tests do not establish
real-device triangulation or production training success.

### Exporting a run's inputs

Actions → **Export run inputs** (`.github/workflows/export-run-inputs.yml`) is dispatch-only.
Set `run` to a lowercase job UUID or `runs/<uuid>/`, optionally ending in `p<16 hex>/`.
For Spool, use `runs/ec644db5-ceaf-4c01-bf89-b261623327c2/`. The default `items` are
`normalize/frames/ normalize/frames_meta.json pose/poses/ place/placement.json`;
any space-separated subset of those four paths is accepted. Every requested item must
exist. The workflow discovers a single populated root or generation and logs which prefix
it used; if several contain requested inputs, dispatch with the explicit generation.

It uses `CLOUDFLARE_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` and
`R2_BUCKET` (default `twin-assets`) to **list and get from the private bucket only**.
Logs contain the selected prefix and aggregate counts and sizes, never file contents or
individual filenames. No plaintext is written to the job summary. Plaintext stays in the
runner workspace and is deleted before upload, with cleanup on failures too.

Download and unzip the `run-inputs-encrypted` workflow artifact within **one day**.
Its only file is `run-inputs.tar.gpg`, encrypted to `.github/keys/run-export.asc`
(primary fingerprint `25398747159F3E911B4DAD38FEC5E5D75D14CBAE`; the workflow also pins
its encryption subkey). On the research machine that holds the private key:

```bash
umask 077
gpg --output run-inputs.tar --decrypt run-inputs.tar.gpg
mkdir -p run-inputs
tar -xf run-inputs.tar -C run-inputs
rm run-inputs.tar
```

Keep decrypted inputs outside the public repository. The private key stays on Harrison's
machine; rotation requires reviewing both the committed public key and the workflow's
fingerprint pins. **Rollback:** delete the artifact or disable the workflow; it never
changes R2 objects. Real production export is verified only by a later operator dispatch.

### Two-date test data: NWM

No Hexapod site has two dates yet, so alignment (M3) and the change map (M5) are tried on
public data: **NWM, "No Wolf in the Meadow"** (Batik, Marin, Kán, Kaufmann, TU Wien;
[doi:10.48436/bphp1-hbb20](https://doi.org/10.48436/bphp1-hbb20), CC BY 4.0). It is drone
video of a 100 × 200 m flood-control site in Vienna on 8 days from August 2025 to March 2026,
exported as 1600 × 900 PNG frames, one zip per timestep (0.4–0.9 GB), with each frame's GPS in
`camera_info.json`.

Actions → **Import NWM test capture** (`.github/workflows/import-nwm.yml`) turns one timestep
into a capture:

1. Run it with `dry_run` on (the default). It downloads `nwm_<timestep>.zip`, checks it against
   the record's MD5, and runs `tools/captures/nwm_import.py prepare`, which writes each frame's
   GPS and time into a JPEG copy's EXIF. The summary gives the frame count, the recording day
   and the median fix. Nothing reaches the API.
2. Run it again with `dry_run` off, and `process` on to queue `photo-reconstruct` straight
   after the upload. It creates a capture named `NWM test (TU Wien, CC BY 4.0) · <timestep>`
   (slug `nwm-tuwien-<timestep>`, `_` written as `-`: `2025-12-04_1` is `nwm-tuwien-2025-12-04-1`),
   credited and licensed as CC BY 4.0, with the median fix as `metadata.lat`/`lon`, which is
   what joins a later timestep to the same site (`epochs.located_or_metadata`). A second
   dispatch of the same timestep fails on the slug instead of duplicating it. The summary names
   the capture as soon as it exists; if the upload stops part-way, dispatch again with that
   `capture_id` to send only what is missing. It refuses any capture but that timestep's NWM one
   (slug and `metadata.dataset.doi` checked).

Before its first write the upload waits up to 60 s for `GET /health` to answer, because an idle API's first request can time out (the first real run's `POST /captures` did, at 120 s). A read is retried on a timeout or a 5xx; a write is never sent twice.

The archive is treated as untrusted: the workflow writes nothing from it to `$GITHUB_ENV`,
moves the dataset to a path it names, and refuses frame names that are not plain file names.

Process the timesteps one at a time and in date order: the second joins the first's site only
once the first has registered and given the site its frame. The importer's assumptions are in
its docstring: time is the DJI clip name's local start plus the frame index at 29.97 fps in
Europe/Vienna, and the altitude is the drone's own `abs_alt`, which differs by about 160 m
between the 2025-08-25 and 2025-11-22 timesteps. No camera make or focal length is written:
the data does not state them.

#### What the first two dates showed (October 2026)

Timesteps `2025-08-25` (filmed 2025-08-29, per the clip names) and `2025-11-22` are in
production as two epochs of one site, "NWM test (TU Wien, CC BY 4.0) · 2025-08-25"
(`e86ca619-340b-4438-b2f8-6ac2dda6f58c`). Each run cost about $0.20–0.22 on Modal (L4 training
is ~95% of it) and took 19–28 min.

- **Alignment (M3) holds across seasons.** Date 1 is placed by its GNSS priors (similarity kept
  at identity, GPS RMS 4.3 m). Date 2 is aligned visually to date 1: 55 of 60 frames
  registered, residual median 9 cm, frame-relative ±0.40 m. The camera poses match NWM's own
  COLMAP model to a median 9 cm and 0.10°. GNSS alone would be 164 m off: the drone's
  altitude reference moved about 160 m between the two flights.
- **Change map (M5): the app shows no change on this pair, by its rule.** Both dates are
  `coarse` (a drone without RTK), each at ±5 m, so the change map's 3σ threshold is about
  ±22 m (`apps/api/app/services/change_maps.py`, ADR 0018) and every cell is "unchanged" or
  "not comparable". The surface grids themselves show the expected leaf fall (median −0.34 m,
  5th percentile −2.65 m in two canopy patches) with the weir and paths stable, plus thin false
  streaks along wall and path edges. The ground layer is unusable from 20–30 m up (8 cells
  compared). Water and weir works show no change between these two dates.

Running both again: dispatch `2025-08-25` with `dry_run` off and `process` on, wait until its
job completes and the epoch registers, then dispatch `2025-11-22` the same way. A slug that
already exists fails the dispatch, so reprocessing an existing capture is a new job queued by
**Process capture** (`process-capture.yml`) with its `capture_id`, date 1 first. Expect 1 m confidence and surface
cells on both dates; much coarser cells mean the confidence grid's level choice has
regressed.

## Security checklist

- No secrets in git; `.env` is ignored, `.env.example` is the template, and everything
  account-specific is a Fly secret or a repository secret.
- The browser ion token has the narrowest scopes and an origin allow-list.
- The API is not a fetch proxy: the only outbound call is the documented ion asset metadata
  read, gated by a server token.
- CORS is explicit, on the API (`API_CORS_ORIGINS`) and on the bucket
  (`infra/cors/production.json`); only `GET/POST/PATCH/DELETE`.
- `pnpm audit --audit-level high` and `pip-audit` run in CI.
- Dataset URLs are validated (scheme, credentials, private hosts in production).
- Reads are open so the world stays viewable; every mutating endpoint requires
  `Authorization: Bearer $API_WRITE_TOKEN`, and the worker uses the same token. So does one
  read: storage reconciliation (`POST /storage/reconciliation`), which walks the private
  bucket and lists what is in it.
- The routes whose cost is the attack are rate-limited per client, in process
  (`app/services/ratelimit.py`): wrong phone keys (each is 200,000 PBKDF2 rounds; a right
  key is never limited), reconciliation, and step-log reads. A refusal is a `429` with
  `Retry-After`. The client is the address in `API_CLIENT_IP_HEADER` (default
  `Fly-Client-IP`, which Fly's proxy sets on every request, and which is believed only when
  `FLY_APP_NAME` says the process is on Fly — anywhere else any client could send it, so
  the socket address is used); behind another proxy set the header that proxy sets, or
  empty to use the socket address. An IPv6 client is its /64, since every address in a
  subscriber's /64 is theirs to rotate through. None of it is reachable by the phone page's
  10-second polling.
- The `/r2/` tile proxy fetches from one pinned bucket host and labels what it serves
  itself; see [the tile proxy](#the-r2-tile-proxy-and-the-one-host-it-serves).
- One queued-or-running job per capture is a partial unique index (migration `0008`), not
  only a check in code, so a double-click on Process is a `409`, not a second run.

## Observability

`apps/web/src/lib/log.ts` and `lib/timing.ts` expose sinks for a vendor (Sentry,
OpenTelemetry). The API adds a `Server-Timing` header, and `fly logs` is the shipper until
there is a reason for another.

**API logs are JSON lines in production** (`app/observability.py`): `time`, `level`,
`logger`, `message`, any structured fields, and `exception` with the traceback. Until this
was configured the API set up no logging at all, so every `twin.api` INFO line (the
production tiles notice, among others) was dropped and warnings came out with no time or
logger name. uvicorn's access and error lines go through the same handler, so one format is
interleaved, not two.

| Variable                    | Default                           | What it does                                                         |
| --------------------------- | --------------------------------- | -------------------------------------------------------------------- |
| `LOG_LEVEL`                 | `INFO`                            | level of the API's own `twin.*` loggers; libraries stay at `WARNING` |
| `LOG_FORMAT`                | `json` in production, else `text` | one JSON object per line, or a line a person reads                   |
| `SENTRY_DSN`                | unset                             | error reporting; unset, `sentry-sdk` is never even imported          |
| `SENTRY_TRACES_SAMPLE_RATE` | `0`                               | the share of requests traced; `0` sends errors only                  |

All four are optional; set `SENTRY_DSN` as a Fly secret (`fly secrets set SENTRY_DSN=…`) —
it is account-specific — and the others the same way if you want something other than the
default. Nothing in `fly.toml` needs to change.

**No line carries a credential.** Every line is redacted before it is written: `Bearer`
values, phone-handoff tokens (`h1.…`), the query string of any presigned URL (its signature
is a working credential for an hour), PBKDF2 hashes, and the literal value of every secret
the process was configured with — `FLY_API_TOKEN`, the password in `DATABASE_URL`, and the
path of `WORKER_HEARTBEAT_URL` and `QUEUE_CHECK_URL` (whoever has a check's URL can ping it,
or keep it quiet) among them. Sentry gets the same treatment, breadcrumbs' `data` included
(its httpx integration records every outgoing request's URL there), and is configured with
no request bodies and no stack-frame locals — a frame holding `Settings` holds every secret
the API has. The wake-up code logs as `twin.worker_wake`, so its INFO lines (which worker
machines a queued job started) are written; as `app.worker_wake` they were dropped.

**A 422 is the caller's fault and a 500 is ours.** Only deliberate validation failures
(`InvalidInputError` in `app/services/errors.py`, URL checks, request validation) are
`422`s. Any other `ValueError` — a failed parse of something the API produced itself, a
pydantic model rejecting a stored row — used to be a 422 too, carrying the bug's own message
as if the caller had made it, and logged nowhere. It is now a `500` whose body says nothing
of the internals, and an `ERROR` line (and so a Sentry event) with the traceback.

The worker's runs have a dead-man's switch, off until it is given URLs (Fly secrets, both
optional; a free healthchecks.io check each is the shape they are written for):

| Secret                 | Pinged                                                                                                                                                  | Alerts when                                                                                 |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `WORKER_HEARTBEAT_URL` | `/start` when a job is claimed and every minute while it runs; success at the end; `/fail` with the reason when it is dead-lettered. Nothing while idle | a run fails, or goes quiet: the worker died, hung or was stopped and nobody resumed the job |
| `QUEUE_CHECK_URL`      | `/start` by the API when a job is queued and none is running; success by the worker when it claims one                                                  | a job is queued and never claimed: no worker, or one that cannot claim (a full disk)        |

**Set the two checks up like this** (healthchecks.io, Simple schedule), or they alert for the
wrong things. healthchecks.io keeps two clocks: the _period_, from the last success, and the
_grace_, which also runs from each `/start` — a run must end within the grace of its last
`/start`, and every `/start` starts it again.

| Check                  | Period  | Grace      | Why                                                                                                                                                   |
| ---------------------- | ------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| `WORKER_HEARTBEAT_URL` | 30 days | 5 minutes  | the keep-alive is a `/start` a minute, so a run that goes quiet alerts five minutes later; nothing is sent while idle, which must not alert for weeks |
| `QUEUE_CHECK_URL`      | 30 days | 10 minutes | a cold start: the machine boots and the worker claims; the long period because an idle deployment queues nothing                                      |

The keep-alive used to be a success ping, which only fed the period: a short period alerted
every time the worker sat idle, and one long enough to stay quiet through that missed a run
that went quiet for hours. A grace shorter than a deploy's handover of a running job (the next worker's claim
sends the next `/start`) alerts on every deploy mid-run.

A ping never blocks the worker and never fails a job (a thread each, a 5 s timeout,
errors logged and dropped). `fly.toml`'s `[[restart]]` restarts a worker that dies
(`on-failure`, ten tries); one that keeps dying is what the two checks report.

**What a job may cost.** `WORKER_JOB_COST_CAP_USD` (default 20, 0 turns it off) is a
ceiling on one job's `costUsd`, across stages and attempts: no GPU call starts past it, a
running one is cancelled when its cost would go over it, and the job is dead-lettered
saying so. `costUsd` on Modal includes the 2 cores and 16 GiB each GPU function reserves
(+$0.222192/h on an L4); it does not include a container's idle minute after its last call.

## Handover

**Four steps.** Create accounts, mint tokens, paste secrets, dispatch. Everything else that
used to be on this list — creating the bucket, the Pages project, the Fly app, the volume,
the database; enabling PostGIS; rewriting the connection string; applying CORS; setting
eleven Fly secrets; seeding; publishing the tiles; checking it — is
`.github/workflows/provision.yml` now.

### 1. Create the accounts

| Account        | Needed for                    | Why no workflow can do it                                                                               |
| -------------- | ----------------------------- | ------------------------------------------------------------------------------------------------------- |
| **Neon**       | Postgres 16 + PostGIS         | sign-up, email confirmation and plan acceptance are acts by a person; there is no API before one exists |
| **Cloudflare** | R2 and Pages                  | same, plus a payment method on the account before R2 will serve                                         |
| **Fly.io**     | the API and the worker        | same, and Fly requires a card on file before it will run a machine                                      |
| **Cesium ion** | terrain and imagery, optional | same. Skip it and the globe still loads, without ion terrain                                            |

Every free tier here is enough to stand this up. The reason none of it is automatable is not
technical: creating an account is agreeing to terms and attaching a means of payment, and a
CI runner cannot consent on your behalf.

### 2. Mint the tokens — with these scopes and no more

A token that lives in a CI secret is a token that is as powerful as its worst day, so each
of these is the narrowest thing that still works.

**Neon** — Account settings → API keys → Create API key.
_Scope:_ Neon's API keys are **account-scoped**; the console offers no per-project key. This
is the one credential on the list that cannot be narrowed, and it is worth knowing: it can
create and delete any project on that account. If that matters to you, make a Neon account
that holds only this project. → `NEON_API_KEY`

**Cloudflare** — My Profile → API Tokens → Create Token → Create Custom Token. Exactly two
permissions, both **Account**-level:

- `Workers R2 Storage` → **Edit** (create the bucket, enable its public URL)
- `Cloudflare Pages` → **Edit** (create the project, deploy to it)

Account Resources: **Include → your one account**. No Zone permissions at all — not DNS, not
Zone Settings, not Cache Purge — because using the managed `r2.dev` URL is precisely what
removes the need for them. → `CLOUDFLARE_API_TOKEN`

Note the account id while you are there: it is the 32-hex string in the dashboard URL.
→ `CLOUDFLARE_ACCOUNT_ID`

**Cloudflare R2, separately** — R2 → Manage API tokens → Create API token.
_Scope:_ **Object Read & Write**, and under "Specify bucket(s)" choose **only** the two
buckets this deployment uses (`twin-assets` and `twin-assets-public` unless you set the
`R2_BUCKET` / `R2_PUBLIC_BUCKET` variables): publishing copies from one into the other with
this pair. See [Narrowing the credentials](#narrowing-the-credentials-operator-steps) for
giving Modal a pair that reaches only the private one. This is an S3-compatible key pair, a different kind of credential from the token above, and there is no
API that mints one — which is why it is on this list. The API needs it in any case:
`OBJECT_STORAGE_ACCESS_KEY` and `OBJECT_STORAGE_SECRET_KEY` are what presign every upload.
→ `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`

If the bucket does not exist yet, create it in the R2 dashboard first so the token can be
scoped to it — or scope the token to the account, run **Provision** once, and then narrow
it. Provisioning creates the bucket either way.

**Fly.io** — `fly tokens create org <your-org>` (or Account → Access Tokens in the
dashboard).
_Scope:_ **org-scoped**, and this is a real widening over what `deploy.yml` alone needs. An
app-scoped deploy token (`fly tokens create deploy -a twin-api`) cannot create the app it is
scoped to, so provisioning cannot use one. Once the app exists you may narrow
`FLY_API_TOKEN` to the deploy token — `deploy.yml` is happy with it — at the cost of having
to widen it again to re-run **Provision**. → `FLY_API_TOKEN`

**Cesium ion** — Access Tokens → Create token, scopes `assets:read` and `geocode`, and set
its **Allowed URLs** to the Pages origin once you know it. It ships inside the bundle and is
readable by anyone who loads the page; the allow-list is the only thing that stops someone
else spending it. → `VITE_CESIUM_ION_ACCESS_TOKEN`

**And one you generate yourself:** `openssl rand -hex 32` → `API_WRITE_TOKEN`. Keep it. The
data console asks for it, the worker uses it, and a Fly secret cannot be read back.

### 3. Paste them into the repository

Settings → Secrets and variables → Actions. Seven secrets are required; the other five are
optional, and two of those five are the Modal pair, which is needed only if a GPU stage is
ever dispatched. [The table above](#secrets) says which is which, and the
[variables](#variables) are all optional — every one of them has a working default, so a
first run needs none of them. If you are going to use a custom domain for the tiles or for the web app,
set `R2_PUBLIC_URL` and `WEB_BASE_URL` now rather than after — changing them later means a
re-run and a rebuild.

### 4. Dispatch

Actions → **Provision** → Run workflow.

- Leave `dry_run` off unless you want a look first. With it on, nothing is created: the run
  reports what already exists and what it would make, and because every lookup is an
  authenticated read it is also the cheapest way to find out that one of your tokens is
  wrong.
- Leave `deploy` on. The run then provisions, deploys, seeds, publishes the tiles, and
  checks the result.

Read the job summary: it prints the API origin, the web origin, the bucket's public URL and
the two repository variables to set so that a **later, standalone** `deploy.yml` dispatch
builds the same bundle. From then on, ordinary deploys are Actions → **Deploy**.

Then look at, in this order:

1. The **verify** job's log. It is the only place the presigned upload and the CORS
   preflight are exercised, and it names exactly what is wrong when one of them is.
2. The web origin: the globe loads and the catalogue lists `synthetic-tree`.
3. `/admin.html`, with `API_WRITE_TOKEN` — create a capture and upload a small file from a
   real browser. Verification proves the API and the bucket agree; this proves a browser
   agrees with both of them.
4. `fly logs --app twin-api` — the worker claiming a `splat-ingest` job you queue.

### What a re-run does

Nothing, if nothing has changed. Every resource is looked up before it is created and every
create that loses a race to an identical one is treated as success:

| Resource         | How it is made idempotent                                                                                                                         |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| Neon project     | found by name; created only if absent. The branch, database and role are read back from the API either way, so both paths produce the same string |
| PostGIS          | `CREATE EXTENSION IF NOT EXISTS`                                                                                                                  |
| R2 bucket        | listed by name; on a create, an "already exists" error is accepted as success                                                                     |
| R2 public URL    | read first, enabled only when it is off; skipped entirely when `R2_PUBLIC_URL` is set                                                             |
| R2 CORS          | `put-bucket-cors` replaces the document wholesale — the API's own semantics                                                                       |
| Pages project    | listed by name; on a create, an "already exists" error is followed by a fetch of the existing project                                             |
| Fly app          | `fly apps list` first                                                                                                                             |
| **Fly volume**   | **counted**, not merely looked for: zero creates one, one creates none, and more than one stops the run rather than adding to the pile            |
| Fly secrets      | set to the same values; `API_HANDOFF_SECRET` is generated only when the app does not already have it                                              |
| Seed and publish | both are upserts over slugs and keys                                                                                                              |

The volume is the one where a duplicate is not an error but a bill — a second 20 GB volume
is charged monthly and nothing would ever mount it — which is why it is the only resource
the workflow refuses to proceed past when it finds the count wrong. It will not clean that
up for you: destroy the spare with `fly volumes destroy <id>` and re-run.

The one thing a re-run does _not_ leave alone: it deploys again, and verification adds
another `Provisioning check <run id>` capture.

### If provisioning half-succeeds

Re-run it. That is the whole procedure, and it is the reason for all of the above.

The jobs are ordered so that a failure stops everything downstream — a Neon that will not
answer means no Fly secrets get set, not a Fly app configured against a database that does
not exist — so the state a failed run leaves behind is a prefix of the state a successful
one would have, and re-running fills in the rest. A few specifics worth knowing:

- **It failed in `infra`.** Nothing downstream ran. Fix the cause and re-run; everything
  already created is found rather than remade.
- **It failed in `deploy`.** The infrastructure is complete. `fly.toml`'s `release_command`
  runs the migrations before any machine is replaced, so a failed migration leaves the old
  version serving and nothing half-applied. Re-run **Provision**, or just **Deploy** —
  but if you dispatch **Deploy** on its own, set `VITE_API_BASE_URL` and
  `VITE_OFFLINE_CATALOG_URL` first or the bundle is built pointing at nothing.
- **It failed in `seed` or `verify`.** Everything is deployed; what is missing is the
  catalogue or your confidence in it. Re-running **Provision** is safe and cheap.
- **`fly volumes` reports two volumes.** Provisioning stops there by design. Destroy one.
- **The `r2.dev` URL could not be enabled.** Enable it by hand under R2 → your bucket →
  Settings → Public access, or connect a custom domain and set `R2_PUBLIC_URL`. Then re-run.

### What is still a human's job, and why

Honestly, and not quietly left on the list:

- **Creating the four accounts.** Consent, identity and payment. No API precedes them.
- **Minting the five tokens.** Every provider requires interactive authentication to issue a
  credential, on purpose. A workflow that could mint its own tokens would be a workflow that
  could escalate itself.
- **Choosing and connecting a custom domain**, if you want one. The DNS side is a change on
  a zone this deployment has no permission over, and asking for that permission would widen
  `CLOUDFLARE_API_TOKEN` from two account permissions to include a zone. Using the managed
  `r2.dev` URL and the `pages.dev` origin is what keeps the token narrow.
- **Setting the ion token's Allowed URLs** to the Pages origin, once you know it. The ion
  API can do this; this deployment deliberately holds no ion credential that is allowed to.
- **Setting the two repository variables** the summary prints, if you want standalone
  `deploy.yml` dispatches to work. Writing a repository variable from a workflow needs a
  personal access token with administrative scope on the repository, which is a much larger
  credential than the two lines of copying it would save.
- **Reading the verify job.** Nothing else in this project has ever spoken to a provider.

### iPhone app — TestFlight (optional)

`.github/workflows/ios.yml` is dispatch-only. Set `bundle_id` to the registered
identifier. All four switches default to false. New runs cancel superseded runs
on the same ref. [All Linux package tests on HWGeekom](../apps/ios/TESTING.md)
must pass before any push.

1. `globe` prepares web resources on Linux. Then `app` (30-minute limit) and two
   `tests` shards (45 minutes each) start together on macOS. The shards default to
   Apple-only simulator tests. Set `full_package_tests=true` to run
   every module and AppSupport. Both modes report all failures and keep
   `ios-test-logs-1` and `ios-test-logs-2`.
2. `app` builds the unsigned Debug app and UI runner together with
   `build-for-testing` on the `HexUITests` scheme. It skips macro validation,
   keeps the raw log alongside formatted output and lists every `error:` line
   in the step summary. It shares a tar of the simulator products and
   `.xctestrun` as `ios-ui-products` for one day. Rerun `app` if it expires.
3. After `app` passes, `ui-tests` (40-minute limit) boots the simulator while
   downloading those products.
4. With `testflight=true`, `archive` (60-minute limit) waits for `app`, both
   shards and the selected UI suite. It creates an ad hoc signed Release archive,
   then exports and uploads the app and symbols on the same runner. The App Store
   Connect export applies the distribution signature. With the input off, this job skips.

The simulator jobs prefer an available iPhone 17 Pro and fall back to the newest
available iPhone/runtime. After checking boot readiness, the UI job runs
`test-without-building -xctestrun` with the two smoke filters or, with
`full_ui_tests=true`, all flows. The default and maximum per-test allowances
are 300 seconds. Even on failure, it exports screenshot attachments with
`xcresulttool export attachments` to `ios-ui-screenshots` and retains the
result bundle, boot log and test log in `ios-ui-result`.

Set `clean_build=true` to bypass SwiftPM and compiler cache restores. Successful
unsigned builds save fresh entries. The archive job only reuses SwiftPM downloads
and never caches release outputs. The archive, which can contain the bundled phone
key, stays on the runner. Signing material is cleaned up even after failure.
Missing signing secrets skip
archiving and upload with a notice. Configure all four repository secrets below.
Make the key in App Store Connect → Users and Access →
Integrations → App Store Connect API, with the **Admin** role: Apple lets only Admin keys
use the cloud-managed distribution certificate the upload is signed with.

| Secret          | Value                                              |
| --------------- | -------------------------------------------------- |
| `ASC_KEY_ID`    | the key's id                                       |
| `ASC_ISSUER_ID` | the issuer id shown above the key list             |
| `ASC_KEY_P8`    | the full text of the downloaded `AuthKey_<id>.p8`  |
| `APPLE_TEAM_ID` | the 10-character team id (Membership details page) |

The iOS globe bundles local Cesium resources. With dependencies already present, run
`heavy bash apps/ios/ci_scripts/build_globe.sh` before XcodeGen. The `globe` job provisions
Node/pnpm, installs the lockfile and runs this command. The app, package shards
and archive download the same `ios-globe-resources` artifact. Full UI tests get
the globe inside the prebuilt app. The smoke transfer excludes `GlobeWeb`.
Xcode Cloud's `ci_post_clone.sh` uses the same command and requires Node 22.12+, pnpm 10
and the installed web dependencies in its environment. The generated approximately 11 MB
resource tree is ignored in git; the source entry, schema and tiny splat fixture are tracked.
Only `globe` receives the existing `VITE_CESIUM_ION_ACCESS_TOKEN` repository
secret, the same public read token used by the deployed web build. The embedded globe
uses world imagery and terrain with that token. Without it, OpenStreetMap imagery
covers bundled Natural Earth; a network failure keeps the bundled map and displays
Map offline. Terrain unavailability is visible. No server secret enters the globe bundle.

The app's public `HEX_API_BASE_URL` defaults to `https://twin-api.fly.dev` (the app
named in `fly.toml`), and `HEX_WEB_BASE_URL` to `https://twin-web-f57.pages.dev`.
The workflow uses `vars.VITE_API_BASE_URL` when set and explicitly passes both build
settings to the simulator build and archive. UI tests use the values already
substituted into the simulator app's Info.plist.
Settings stores a pasted API credential in the Keychain and shows only that value.
It overrides the bundled phone key; clearing it restores the bundled fallback.
The optional GitHub secret `PHONE_API_TOKEN` is the phone key itself. Only the
TestFlight archive step receives it, through its environment as `HEX_API_PHONE_TOKEN`,
and embeds it in Info.plist. Build and test jobs receive no phone key. Empty or
unexpanded build settings mean no bundled credential. The write token is never
supplied to the iOS workflow.

On Fly, `API_PHONE_KEY_HASH` holds one or more comma-separated PBKDF2 hashes, never
the key itself. All accepted keys share the phone-created capture scope and rolling
`API_PHONE_DAILY_CAPTURES` budget. To hash a key without putting it in command arguments
or shell history, run this from `apps/api` and type/paste the key at the hidden prompt:

```bash
read -rs -p 'Phone key: ' phone_key; printf '\n'
printf '%s' "$phone_key" | uv run python -m app.scripts.phone_key_hash
unset phone_key
```

The helper reads stdin, normalizes case and surrounding whitespace, and prints only
its salted hash. Append that hash to the existing Fly `API_PHONE_KEY_HASH` value,
separated by a comma, so already-installed builds keep working. Set the same new key
as GitHub `PHONE_API_TOKEN` for future TestFlight archives; retire an old hash only
when those builds no longer need access. Do not replace the existing hash during
this rollout.

**The iPhone app's key has its own Fly secret.** Fly cannot read a secret back, so a
workflow cannot append to `API_PHONE_KEY_HASH`. The app's key is hashed into
`API_PHONE_APP_KEY_HASH` instead; the API accepts the keys of both settings with the same
scope. Actions → **Phone key → Fly** (`.github/workflows/phone-key.yml`, dispatch only)
hashes the `PHONE_API_TOKEN` secret and stages the hash with `flyctl secrets import --stage`,
so the next **Deploy** applies it. The key is never printed; only the hash reaches Fly.

Actions → **Phone key · production smoke** (`.github/workflows/phone-smoke.yml`) is
dispatch-only and reads the `PHONE_API_TOKEN` repository secret. Its optional
`api_base_url` input defaults to `vars.VITE_API_BASE_URL`, then the `fly.toml` app's
HTTPS origin. It checks the phone key, uploads the synthetic yard-small bundle,
reads its capture, asks a scan question with no keyframes, and checks write refusals.
It never calls `process-bundle`, deploys, or queues reconstruction. Each run leaves
one smoke capture; the log and step summary print its UUID for later manual cleanup.
A missing `ANTHROPIC_API_KEY` on Fly skips Ask distinctly; other failures fail the run.
Tokens, presigned URLs, response bodies and request headers are never printed.
The same script runs locally with `PHONE_API_TOKEN` in the environment:
`python3 scripts/phone_smoke.py --api https://twin-api.fly.dev`.

The bundled phone key can create/resume its own capture bundles, upload their archive
parts, queue bundle processing, ask about phone captures or their sites, read its own
capture status, and read/search entities on those sites. It also retains the existing
`/phone` routes. It cannot delete, change catalog/admin/worker/research data, dedupe
entities, or access other captures/sites. Anonymous public reads stay open; supplying
a recognized phone key on a route outside its allowlist is refused. Debug fixture media is copied
only into Debug app bundles; Release removes it.

See [Globe testing](../apps/ios/Modules/Globe/TESTING.md) for local commands and device gates.
No deployment or workflow run is required to build these resources locally.

## What is unverified

Undersold on purpose. Most of this list was written before production existed. The
operator has since deployed it, but nothing here has observed that deployment. So each item
below is still true of this repository's evidence, whatever it now says about the world:

- **Historical pre-deployment checklist (superseded by the GPU measurements above).**
  At the original handover these were unproven:
  - the Modal image has never been built by Modal;
  - `ModalAdapter` has never spoken to a live workspace;
  - no gsplat training run has happened.

  What _is_ verified:
  - the App builds locally and in CI;
  - the original gsplat v1.5.3 CLI accepted the pipeline argv in a CPU replica;
    the current source image runs `check_trainer.py` during its own build;
  - the original wheel was pinned by sha256; the current library and examples share
    the source commit documented above;
  - the whole smoke flow passes locally with `--rehearse`.

  Two things only the first build and run can prove: that the CUDA image compiles
  fused-ssim, and that `modal_adapter.GPU_NAMES` names tiers Modal accepts. An App with a
  wrong GPU name builds fine locally and is refused only server-side.

- **The worker image's COLMAP has not run on Fly.** CI builds the image and asserts the
  version. Pose on a real capture on a Fly machine is an extrapolation from the timings in
  `tools/pipeline/README.md`, measured on a 4-core development container.
- **Handover commands were written from documentation.** Every command in the handover was
  written from the tools' documented interfaces, and none has been run from this
  repository.
- **Waking the worker has not met Fly's API.** `app/services/worker_wake.py` is written
  against the Machines API's documented shapes (`GET /v1/apps/{app}/machines`,
  `config.metadata.fly_process_group`, `POST …/machines/{id}/start`, a `FlyV1 …` token in
  `Authorization`) and tested against a stand-in for it. That a deploy token may start
  machines, that a stopped worker comes back with its volume, and Fly's suspend of the
  1 GB `app` machine have not been observed from here. `QUEUE_CHECK_URL`'s worker half
  (the ping on claim) is a separate change.
- **`provision.yml` has never run, and could not have been tested from where it was
  written.** `api.cloudflare.com`, `api.fly.io`, `api.neon.tech` and `registry.fly.io` are
  all unreachable from that environment — which is the workflow's whole premise, and also
  why not one of its requests has ever been sent. Its API shapes come from the providers'
  documented interfaces, and those documentation sites were unreachable too. In rough order
  of how sure they are:

  | Call                                                                  | Confidence                                                                                                                                                                                                                                                                                                                 |
  | --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
  | `GET/POST https://console.neon.tech/api/v2/projects`                  | reasonable — a stable, widely-used endpoint                                                                                                                                                                                                                                                                                |
  | Neon's branches / databases / `connection_uri` chain                  | moderate. `connection_uri` takes `branch_id`, `database_name` and `role_name`; whether all three are required is not certain, and the branch is picked by a `default == true` field with a first-branch fallback                                                                                                           |
  | `psql … CREATE EXTENSION postgis` on Neon                             | moderate. Asserted, not evidenced, that Neon's owner role may install PostGIS without the console                                                                                                                                                                                                                          |
  | `GET/POST /accounts/{id}/r2/buckets`                                  | reasonable. The list response is read as `.result.buckets` with a bare-array fallback                                                                                                                                                                                                                                      |
  | **`PUT /accounts/{id}/r2/buckets/{name}/domains/managed`**            | **least sure of anything here.** The path, the `{"enabled": true}` body and reading the hostname back out of `.result.domain` are all reconstructed from memory of Cloudflare's R2 API, not read. If one call in this file is wrong, expect it to be this one — and it fails with an instruction to enable the URL by hand |
  | `GET/POST /accounts/{id}/pages/projects`                              | reasonable, including `.result.subdomain`                                                                                                                                                                                                                                                                                  |
  | `flyctl apps create` / `volumes create --yes` / `secrets set --stage` | moderate. `--stage` and `--yes` are documented flags but were not run, and flyctl's `--json` field casing has changed across versions, which is why the jq accepts either                                                                                                                                                  |
  | `aws s3api put-bucket-cors` against R2                                | unchanged from C1: still the first thing that will meet the real R2 API                                                                                                                                                                                                                                                    |

- **The bucket split is code and documentation, not a deployed fact.** The exposure it
  removes is verified — Cloudflare's public-bucket page was read on 2026-09-22 and says a
  public bucket exposes "the contents of their R2 buckets", with no prefix scoping, and
  documents `r2.dev` as rate-limited and "intended for non-production traffic". What is
  unverified is the other side: no R2 account has two buckets, no `CopyObject` has crossed
  between them, and `provision.yml`'s two-bucket path has run exactly as often as its
  one-bucket path did, which is never. `apps/api/tests/test_publish_bucket.py` proves the
  split against moto, which is layout and not authorisation.
- **The four-step handover is a claim, not a measurement.** Nobody has followed it. The step
  count is honest about what the workflow attempts, not about what it achieves.
- **Cloudflare Containers.** The claims in ADR 0007 about GA, sleep-on-idle and the Durable
  Object entrypoint are second-hand; `developers.cloudflare.com` is unreachable from here.
- **`fly.toml` has never been parsed by flyctl.** CI parses it with `tomllib` and checks the
  commands it names exist in the image, and that is all. Key names, `auto_stop_machines`
  accepting a string, `initial_size` on a mount, per-process `[[vm]]` blocks: all from Fly's
  documented schema, none exercised.
- **`wrangler.toml` has never been read by wrangler.** If it is rejected, deleting it and
  passing the directory positionally (`wrangler pages deploy apps/web/dist --project-name
twin-web`) is the equivalent.
- **`infra/pages/_headers` has never been served by Pages.** The syntax is Pages'; the
  effect has not been observed.
- **The R2 `AllowedHeaders` question is still open**, as flagged above.
- **Neither workflow has ever run.** Not once, not with dummy credentials. What CI does
  check, on any pull request that changes `.github/` or this document, is that both files parse as YAML, that neither has grown a `push`
  trigger, and that every `secrets.*` and `vars.*` name they read appears in this document.
- **The r2.dev URL makes the whole bucket public**, `captures/` included. That is stated
  above rather than discovered later, but it is a property of this design that nobody has
  seen in operation either.
- What _is_ verified, on any pull request that changes what goes into the image: the image builds, the API in it is healthy against a
  real Postgres, the recipe catalogue lists both recipes, the pipeline imports in the image's
  venv, the worker starts and exits cleanly, a production configuration starts, a
  misconfigured one refuses to, and every command `fly.toml` names exists in the image.

### Worlds and Land personal-testing release

First dispatch **Deploy** with `target=preflight` to exercise the private backup
and migration rehearsal without replacing applications, creating volumes, or
publishing the frontend. Then dispatch with `target=everything` and `enable_land=true`. This passes
`VITE_ENABLE_LAND_EXPLORATION=true` to the browser build. Before every API release,
the workflow uses the existing Neon and private R2 credentials to back up the
running API's database, verifies the uploaded backup by downloading it, restores
it into temporary local PostGIS, and rehearses all migrations through the release's single head (`0031` now).
The workflow summary records the private backup key and checksum. Backups remain
under `operations/backups/worlds-land/` in the private bucket; do not make them public
or delete them until the testing release has been accepted and normal retention applies.

After verifying all existing API replicas share the source database and have no
independent Worlds ledgers, the workflow consolidates the API to one replica.
The Fly configuration now runs one API machine with a separate 1 GB Worlds volume
and an independent 1 GB Land research process. `--ha=false` prevents an extra API
machine with a separate ledger. The API stays running so Worlds lease cleanup
continues between requests ([keeping the API awake](#keeping-the-api-awake)); the
research process exits after five idle minutes and is woken when research is queued.
Both worker groups can stop, and the Fly liveness probe does not query Postgres, so
Neon can scale to zero after its idle delay when no other clients query it. See
[waking the worker](#waking-the-worker-and-letting-neon-sleep) for console checks.
The capture worker and its existing volume remain separate. All Worlds paid
provider provisioning flags remain false. Existing private-storage, API-token and
Anthropic secrets are shared with the research process; no new secret values are
baked into the web build. See [the testing checklist](WORLDS_LAND_TESTING.md).

### iPhone deep answers (optional)

`POST /v1/ask` accepts `API_WRITE_TOKEN` or the scoped phone key and reuses the existing
`ANTHROPIC_API_KEY`. No additional API secret is needed. `ASK_MODEL` selects the
reasoning model independently of other services; keep the identifier in runtime
configuration. `ASK_ANALYSIS_ENABLED` defaults to false, and `ASK_ANALYSIS_APP`
defaults to `hex-analysis`. Without analysis, the answer must acknowledge missing
scene evidence. Without the API key, new questions return 503; saved answers can replay.

The API needs its existing Modal extra and the existing `MODAL_TOKEN_ID` and
`MODAL_TOKEN_SECRET` to dispatch analysis. The analysis wrapper receives a signed,
15-minute read URL for one private bundle; it needs no bucket credentials or new
storage secret. Returned mask artifacts are written by the API through its existing
private object-storage credentials. Never pass these capabilities to model tools or
put them in a `VITE_` setting.

`tools/analysis/modal_app.py` defines a separate optional app, without deploying it.
It currently supplies CPU bundle/context access and explicit unavailable inference
backends. Do not enable it expecting GPU inference: dependency/weight provisioning,
GPU allocation, plant-backend choice and live verification remain open. If a chosen
backend requires a new weights secret, document its exact name here before adding it.
See [Ask](ASK.md) for coordinates, persistence, replay and verification limits.

### Test copy and backup checks (optional)

None of these is needed for production. [Operations](OPERATIONS.md) says how to make each one.

- Secrets: `BACKUP_ENDPOINT_URL`, `BACKUP_READ_ACCESS_KEY`, `BACKUP_READ_SECRET_KEY`, `FLY_STAGING_API_TOKEN`, `STAGING_API_PHONE_KEY_HASH`, `STAGING_API_WRITE_TOKEN`, `STAGING_DATABASE_URL`, `STAGING_MODAL_TOKEN_ID`, `STAGING_MODAL_TOKEN_SECRET`, `STAGING_OBJECT_STORAGE_ACCESS_KEY`, `STAGING_OBJECT_STORAGE_ENDPOINT_URL`, `STAGING_OBJECT_STORAGE_SECRET_KEY`, `STAGING_SENTRY_DSN`.
- Variables: `BACKUP_BUCKET`, `FLY_STAGING_ORG`, `REQUIRE_STAGING`, `STAGING_API_CORS_ORIGINS`, `STAGING_OBJECT_STORAGE_BUCKET`, `STAGING_OBJECT_STORAGE_PUBLIC_BUCKET`, `STAGING_OBJECT_STORAGE_PUBLIC_URL`, `STAGING_VITE_SENTRY_DSN`.
