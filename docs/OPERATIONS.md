# Operations

Running WorldOps: the test copy, backups, alerts, and what to do when one fires.
Deployment itself is `docs/DEPLOYMENT.md`.

## Test copy

Production's apps under `-staging` names, in a Fly organization of their own, on a Neon
branch and R2 buckets of their own. Everything sleeps when idle.

| Production           | Test copy                                              |
| -------------------- | ------------------------------------------------------ |
| `twin-api`           | `twin-api-staging`                                     |
| `hex-scene-room`     | `hex-scene-room-staging`                               |
| `hex-scene-services` | `hex-scene-services-staging`                           |
| Pages `main`         | Pages branch `staging` (`staging.<project>.pages.dev`) |
| Neon default branch  | Neon branch `staging`, empty, migrated by the deploy   |
| R2 `twin-assets*`    | R2 `worldops-staging`, `worldops-staging-public`       |

Deploy: Actions, **Deploy**, target `staging` (it calls `deploy-staging.yml`), on the branch to test. The
Fly configs are rendered from production's at deploy time (`.github/scripts/staging.py`),
so the test copy cannot drift from what it tests. Its data is test scans only: never a
copy of customers' scans.

**Test copy first.** With the repository variable `REQUIRE_STAGING=true`, production's
deploy (`deploy.yml`) takes only a commit that **Deploy test copy** has deployed
successfully (dispatched itself, so it needs that workflow on `main` first).
`skip_staging_gate` is for emergencies and says so in the run.

### Setting it up (once)

1. Fly: create the organization (`fly orgs create worldops-staging`) and an org token
   (`fly tokens create org -o worldops-staging`). Repository secret `FLY_STAGING_API_TOKEN`,
   variable `FLY_STAGING_ORG=worldops-staging`.
2. Neon: a branch `staging` from an empty parent (or reset after creating it), and
   `STAGING_DATABASE_URL` = its direct (not pooled) connection string.
3. R2: buckets `worldops-staging` and `worldops-staging-public`, one key limited to both.
   Secrets `STAGING_OBJECT_STORAGE_ENDPOINT_URL`, `_ACCESS_KEY`, `_SECRET_KEY`; variables
   `STAGING_OBJECT_STORAGE_BUCKET`, `_PUBLIC_BUCKET`, `_PUBLIC_URL`, and
   `STAGING_API_CORS_ORIGINS=https://staging.<project>.pages.dev`. Apply the CORS rules
   in `infra/cors/` to both buckets.
4. `STAGING_API_WRITE_TOKEN`: a new random token (`openssl rand -hex 32`), never production's.
5. Optional: `STAGING_API_PHONE_KEY_HASH` (a test phone key), `STAGING_SENTRY_DSN`,
   `STAGING_VITE_SENTRY_DSN`, `STAGING_MODAL_TOKEN_ID` / `_SECRET` (builds on the test copy).

## Backups

| What             | How                                                                           | Kept        |
| ---------------- | ----------------------------------------------------------------------------- | ----------- |
| Database, recent | Neon instant restore; the current plan allows no longer (paid plans: 7 days)  | 6 hours     |
| Database, daily  | The API streams `pg_dump` to the private bucket (`app/services/db_backup.py`) | 35 days     |
| Finished models  | In the database today, so in the daily copy; R2 copy once they move           | as above    |
| Raw scans        | R2 only, one copy (R2 stores each object redundantly)                         | as uploaded |

35 days is also the promise a customer's full delete can keep: their data is gone from
backups within 35 days.

**Where the daily copy goes.** `BACKUP_TO_STORAGE=true` (`fly.toml`) puts it in the app's
private bucket under `operations/backups/daily/`, with the app's key. That covers losing
the database, not losing the storage key. Better, once someone makes them: a bucket
`worldops-backups` with a key that opens only it, then on `twin-api`
`fly secrets set BACKUP_BUCKET=… BACKUP_ACCESS_KEY=… BACKUP_SECRET_KEY=…`, which takes over.
`BACKUP_CHECK_URL` adds the alert. The first copy is taken a minute after a deploy, then
every 24 hours.

**Proving it.** Actions, **Deploy**, target `restore-check`: restores the newest copy into a
throwaway PostgreSQL 18 with PostGIS and checks its sha256, table count and migration. It
uses the private bucket's key until `BACKUP_READ_ACCESS_KEY` / `BACKUP_READ_SECRET_KEY` /
`BACKUP_ENDPOINT_URL` and the variable `BACKUP_BUCKET` exist. Run it monthly.

**Before a risky migration.** A Neon snapshot of the production branch, restored to a new
branch (never finalized) and compared by row counts. The plan allows few manual snapshots,
so give each an expiry.

### Restore

- **Minutes or hours ago (bad migration, bad delete):** Neon console, Branches, the
  default branch, Restore, pick the time just before. Neon keeps the pre-restore state as a
  branch, so the restore itself can be undone.
- **Older, or Neon itself is gone:** take the copy from `operations/backups/daily/YYYY/MM/`,
  check its sha256 against the `.json` beside it, create an empty PostgreSQL 18 database
  with PostGIS, then `pg_restore --no-owner --no-privileges --single-transaction
--exit-on-error -d <url> <copy>.dump`, point `DATABASE_URL` at it and deploy.

## Alerts

All free tiers. Each goes to email and to the phone (the Sentry app and Healthchecks'
push integration).

| Alert                      | Where                               | Fires when                                     | First step                                                 |
| -------------------------- | ----------------------------------- | ---------------------------------------------- | ---------------------------------------------------------- |
| API error                  | Sentry, `api`                       | an unhandled error or a 500 (API and worker)   | the event's traceback; `fly logs -a twin-api`              |
| Browser error              | Sentry, `web`                       | an uncaught error or a `log.error` on any page | the event's page and message                               |
| API down                   | Sentry uptime                       | `/healthz` fails from outside                  | `fly status -a twin-api`, then `fly logs`                  |
| Build went quiet or failed | Healthchecks `WORKER_HEARTBEAT_URL` | a run fails, or stops pinging for 5 min        | the job in the console; `fly logs -a twin-api -i worker`   |
| Build never started        | Healthchecks `QUEUE_CHECK_URL`      | a job queued and unclaimed for 10 min          | worker machine state; free disk (`worker-disk.yml`)        |
| Backup missed              | Healthchecks `BACKUP_CHECK_URL`     | no copy in 26 h, or a copy failed              | the `/fail` body; `fly logs -a twin-api` for `twin.backup` |
| Modal spend                | Modal usage alert                   | the month passes the alert amount              | Modal dashboard, Usage, by app                             |

Healthchecks settings: heartbeat period 30 days, grace 5 min; queue period 30 days, grace
10 min (DEPLOYMENT.md § Observability says why); backup period 1 day, grace 2 hours.

Not yet covered: errors inside the live room and live builder (`tools/live`). Their logs
are in `fly logs -a hex-scene-services`.
