# Teloverse operations

These are release procedures. Keep approvals, configuration values, evidence and incident records in the private operations log. An operator records the change, owner, UTC time, acceptance checks and rollback result. Rehearse on an isolated copy first. Nothing here authorizes a deployment.

## Pages and API availability

1. Set `CSP_REPORTS=true` on the API. Exclude `/api/v1/csp-report` from proxy, access and tracing logs before accepting traffic. Verify that only the constant counter message reaches logging. The API accepts at most 8 KiB, requires a length and checks the stream. Each process admits a burst of 20 and refills ten per minute across all clients. Reports are discarded. Use browser developer tools on a test build for directive detail.
2. Set `DOCS_CSP=report` for the API reference and redirect page. Set `DATABASE_OUTAGES=true` for the retryable 503. Check readiness through `/api/v1/health`. Process liveness deliberately remains independent of the database. Clients preserve pending work, wait for Retry-After and resume by bundle UUID. A lost response does not justify replaying a non-idempotent write.
3. From the repo root, build the full web and home bundles and run `node --test infra/ops/pages.test.mjs` with a dedicated E2E_PORT. It intercepts network calls locally. Check the two release sites and home separately before each promotion. In the packaging environment set `OPS_API` to the HTTPS API origin used in the build, `CSP_MODE=report` and optionally `OUTAGE_PAGE=true`. Set `CSP_ORIGINS` to the comma-separated exact HTTPS and WSS origins for configured tiles, upload storage, media, rooms and telemetry. Omit it if unused. For each fresh bundle run `node infra/ops/pages.mjs web` or `node infra/ops/pages.mjs home` **after** copying the site's existing `_headers` and **before** publishing. Use a separate packaging step for each site. Verify the final headers on the root, clean URLs, finder frame and static legal documents. Pages applies [static headers](https://developers.cloudflare.com/pages/configuration/headers/) to static assets. Keep dynamic HTML in the API covered separately.
4. In a test environment exercise the configured sign-in redirect, scanner, viewer, Cesium workers and WebAssembly, room, maps, payment and signed uploads. Verify the 503 dialog on mobile and desktop without losing the underlying form. Observe a complete traffic cycle with the report counter and no unexplained violations. Resolve any violations before selecting `enforce` for the corresponding setting. Inline scripts require an audited hash. Keep new origins specific. Return to `report` on regressions.
5. To roll back, rebuild from clean outputs with the packaging settings unset and set `DOCS_CSP=off`. Disable collection after old headers drain. Unset `DATABASE_OUTAGES` separately to return to legacy API behavior.

## Tenant isolation

0082 adds an invoker function. It leaves policy activation to an operator. At integration point its predecessor to the release head. Check a forward upgrade and a read and write from the previous release before switching over.

1. On a database with no overlapping policies, provision the dedicated `teloverse_tenant` NOLOGIN role with no ownership, memberships, superuser, create or bypass powers. Use a dedicated application login with no inherited role privileges. Allow it to SET ROLE to this role without inheritance. Keep the migration, identity, retention and worker credentials separate. Verify the public schema is writable only by trusted migration roles.
2. In `apps/api`, run `uv run alembic upgrade head`, then as table owner run `uv run python -m app.scripts.tenant_security install` against the direct URL. Use a low lock timeout in a change window. The installer refuses overlapping policies. Check the scope list against all tenant tables in the combined release. Check each role's effective grants including memberships and PUBLIC. Rerun the policy coverage and restore drills on that schema.
3. Turn on `TENANT_RLS=true` for the API. The gate resolves membership and shares before the handler. Its customer and place-key sessions change role and bind the selected account and optional place via [transaction-local settings](https://www.postgresql.org/docs/current/functions-admin.html). Descendant policies depend on parent visibility. No client header is passed to SQL as the tenant. Global identity operations are listed in `services/tenant_scope.py`. They span accounts for selection, departure, invitation budgets and owner limits. Service, founder operator, device and worker paths keep their gate checks and existing database grants. Review these boundaries with every new route. This second check assumes trusted application SQL and the [PostgreSQL role model](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).
4. Compare actual query counts with the switch off and on. Expect one extra statement per handler transaction. Check multi-commit paths before activation. Verify a wrong account, a valid direct share, a key, founder access, background work and a pool of one through commit and rollback.
5. For rollback unset the API switch, drain scoped transactions and verify the old release. Leave additive schema in place. For removal, first verify nobody added policies or grants since installation. Run the operator command with `uninstall`, revoke the SET ROLE grant and retire the empty role. Never uninstall under an active scoped API.

## Recovery copies

Use a separate private S3 bucket with public access blocked, encryption, versioning, and an independent recovery reader. The archive writer has only the [writer policy](../infra/ops/archive-writer.json), with the placeholder replaced locally. Confirm no other grants. Configure the [lifecycle](../infra/ops/archive-lifecycle.json) with a separate administrator. Check [conditional create support](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes-enforce.html) for both single and multipart operations. On a disposable bucket prove that creation succeeds and repeat writes, deletion, version deletion, lifecycle changes and reading fail with the writer. Keep the source identity read-only, restricted to listing and retrieving the recording prefixes.

- Run the job outside the serving processes. Provide `DATABASE_URL` to a full read-only dumper, `OBJECT_STORAGE_BUCKET`, `OBJECT_STORAGE_ENDPOINT_URL`, `OBJECT_STORAGE_ACCESS_KEY`, `OBJECT_STORAGE_SECRET_KEY` and region for source reads. Provide `OPS_ARCHIVE_BUCKET`, `OPS_ARCHIVE_REGION`, `OPS_ARCHIVE_ACCESS` and `OPS_ARCHIVE_SECRET` for destination writes through a private environment. Use pinned PostgreSQL tools at least as new as the server, encrypted scratch space large enough for the compressed database and a private scheduler with single-run locking.
- Enable `OPS_ARCHIVE=true`. Schedule `uv run python -m app.scripts.archive` daily in `apps/api`. Each unique prefix contains the database, capture sources, live segments and request videos, private checksum manifests and a final `complete` marker. Only completed runs count. Reconcile a moving source against the database at restore time. Retry failed runs with a fresh prefix. Check elapsed time and storage growth. Once verified, disable the separate legacy schedule by unsetting its bucket and fallback switch. Never assign the archive writer to a pruning job.
- Target up to one day of data loss between completed snapshots. The lifecycle requests expiration after 14 days and removes noncurrent versions after one more day. Verify actual expiry against deletion receipts and legal holds. Reapply erasures made since the selected snapshot before returning any data to service. On rollback stop scheduling and remove the writer credentials. Preserve the recovery reader and lifecycle. Resume only an approved alternate backup plan.
- **Monthly cost estimate**, before allowances, taxes and discounts. A 1 GB compressed dump and 10 GB of changed or unchanged recordings copied daily, with 15 days of copies, consume about 165 GB. At the [published S3 Standard example rate](https://aws.amazon.com/blogs/storage/monitor-data-transfer-costs-related-to-amazon-s3-replication/) of USD 0.023 per GB-month that is about USD 3.80 per month for storage. Daily source reads total about 300 GB per 30 days. Add provider transfer, [requests, restores and version overhead](https://aws.amazon.com/s3/pricing/) and compute using actual region and object counts before approval. Budget separately for database transfer.

### Restore drill

Quarterly and before changes to retention, select a complete run, compare its marker count to the recording manifests, and review the archive's provenance in the private log. Use the read-only recovery credential and an isolated, empty PostgreSQL database with matching extensions and roles. Keep outbound jobs, customer access and webhooks disabled. A dump can contain executable SQL. Never restore an untrusted copy.

From `apps/api` run the following with private `RESTORE_DATABASE_URL` and `RESTORE_PREFIX` ending in a slash. Set the archive variables for the reader only.

```sh
uv run python - <<'PY'
import os
from app.scripts.archive import archive_client, restore
restore(archive_client(), os.environ["OPS_ARCHIVE_BUCKET"],
        os.environ["RESTORE_PREFIX"] + "database.dump.json",
        os.environ["RESTORE_DATABASE_URL"])
PY
```

Use `archive.download(reader, bucket, manifest, file)` with a fresh temporary binary file for each recording. It verifies size and SHA-256 and returns the original object key. Reconcile with the restored inventory before uploading to clean private storage. Never use returned keys as local paths. Check migration head, RLS grants, owner and membership counts, audit continuity, sample playback, deletion receipts, and new writes with the previous release. Record measured recovery time, recovery point and discrepancies. Destroy the drill environment under the approved retention policy. For actual recovery require a second operator's sign-off, switch traffic gradually and retain the old target isolated until acceptance.

## Monitoring and capacity

Run these commands from `apps/api` on an independent private scheduler. The watcher writes fixed alert codes to stderr and exits nonzero on any alert. Assign a person to acknowledge each run and watch for a missed run. A different sender can implement `Sender` and be passed to `ops_watch.run`. No external delivery is configured here.

- Set `OPS_WATCH=true` on the collector and watcher. Provide the collector with a read-only database URL in `DATABASE_URL` and the archive bucket variables for a **list-only** identity. Set `OPS_COUNTERS` to the local file produced by sign-in and billing. Require UTC `sampled_at`, nonnegative integer `webhook_failures` for the last ten minutes, `signins` for failed sign-ins in those ten minutes and `previous` for failures in the preceding ten. No identifiers. Verify each producer against its own logs before enabling. Missing, incomplete or stale input must be investigated.
- Every ten minutes run `uv run python -m app.scripts.ops_sample`. Write stdout to a private temporary file, and rename atomically to `OPS_SAMPLE` only on success. Page the operator on failure. Run `uv run python -m app.scripts.ops_watch` even when collection failed. Supply `OPS_API`, `OPS_SAMPLE`, `OPS_PROJECT`, a least-privilege project monitoring credential in `OPS_MONITOR_KEY` and the verified plan limits in `OPS_PLAN` as a JSON object with positive integers `compute` (CU-seconds), `storage` (bytes) and `transfer` (bytes).
- This checks the plan every run, including the daily review. The probe uses the [project billing counters and summed logical branch sizes](https://neon.com/docs/introduction/usage-calculations). Compute and network transfer accumulate for the billing period. Storage is a current cap. Confirm the project is the unit of billing and the dashboard agrees, including at reset. For shared allowances obtain an aggregate feed or allocate conservative per-project budgets first. Count monitoring queries, backups and retries in the forecast.
- At 70% of any allowance review growth and days to reset, reduce optional work, and arrange headroom with the owner. At 90% escalate immediately, defer nonessential workloads and agree on capacity before resumption. Never authorize spending automatically. Treat missing plan data or a stale sample (over 15 minutes old or from the future) as a monitoring incident. A healthy probe does not clear capacity alerts.
- On `erase-overdue`, inspect the seven-day queue, investigate jobs still running, reconcile external copies, retry the approved purge and verify the receipt. On `backup-overdue` (no completion or older than 26 hours), verify the scheduler, space and bucket grants, take a new snapshot and rehearse recovery. On any webhook failure, reconcile provider events with the idempotency ledger before approved replay. On a sign-in rise (at least five failures and at least twice the prior window), review provider health and rate limits. On `api-down` check process liveness separately from database readiness, review capacity and enter incident response. Acknowledge recovery only after two healthy checks and queue reconciliation.
- Disable by stopping both schedules and unsetting `OPS_WATCH`. Withdraw scoped credentials and arrange manual daily checks before retiring the monitor.

## Dependency updates

Use the repository owner's settings to enable the dependency graph, alerts and [Dependabot security updates](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/manage-your-dependency-security/customizing-dependabot-security-prs). First set the repository variable `DEPENDABOT_FAST=true` so bot-authored PRs take the existing fast checks. The [configuration](../.github/dependabot.yml) sets the version-update PR limit to zero. Test the classification locally with `python3 -m unittest discover -s .github/scripts`. Review the first security PR's job selection, lockfiles and release notes. Require the normal local release gate and human review before merging. Manual dispatch still selects full checks. To reverse, disable security updates and remove the variable. Changes to CI configuration itself follow the normal review path.

## Incident and breach runbook

1. The on-call operator starts a private UTC timeline, assigns an incident lead, communications owner and evidence custodian, and records discovery time and severity. Escalate suspected exposure, data loss or widespread unavailability immediately. Use a clean channel and restrict access to responders.
2. Preserve original logs, change records, alerts, affected resource references and audit exports with hashes, collection times and custody. Minimize personal data and consult counsel about legal holds. Scope affected tenants, people, categories of data, time range, regions, vendors and likely consequences. Separate confirmed facts from hypotheses.
3. Contain using the smallest reversible action. Pause the affected job or deployment, isolate the service, revoke implicated access and rotate credentials through approved channels. Keep recordings queued. Preserve evidence before restoring. Record decisions and reassess scope after containment.
4. The privacy lead and counsel determine contractual and statutory deadlines from the applicable awareness time, including processor, controller and individual duties. Record the decision and rationale even for no notification. Obtain approval for each notice. Include affected categories, likely impact, mitigations, protective actions, contact route and next update time. Track recipients, timing and delivery privately. Do not publish customer information in tickets.
5. Correct the cause in review, run the regression and isolation suite, verify restores and recent deletions, and reconcile uploads, webhooks and access changes. Restore service in stages with an explicit rollback point. After recovery, retain required evidence, release holds with approval, record lessons and owners, and test corrective actions by the agreed date.

## Access review

Quarterly and on role change or departure, an independent reviewer and system owner sign a private dated record.

- [ ] Export effective memberships, inherited privileges, support grants, service identities, repository and deployment permissions, provider roles, recovery access and devices.
- [ ] Match each grant to a current owner, business purpose, minimum scope, expiry and last use. Check independent recovery, two-step verification and separation of approval from execution.
- [ ] Revoke stale grants, sessions, keys and devices. Rotate shared material after changes and verify denied access and continuing service.
- [ ] Sample audit records, verify retention, record exceptions with deadlines and obtain independent closure evidence.

## SOC 2 readiness inventory

This is a planning map. Operating effectiveness and attestation require independent evidence over the review period.

| Criteria                                  | Implementation to inspect                                          | Evidence still required                                           |
| ----------------------------------------- | ------------------------------------------------------------------ | ----------------------------------------------------------------- |
| CC1–CC2 governance and communication      | Repository review instructions and incident roles                  | Named accountable owners, training and sign-off                   |
| CC3 and CC9 risk and suppliers            | Capacity budget, dependency settings, recovery estimate            | Approved risk register and periodic vendor reviews                |
| CC4–CC5 monitoring and control activities | Watcher, alert tests and access checklist                          | Scheduler history, delivery, acknowledgments and review samples   |
| CC6 logical access                        | Gate, membership tests, transaction policies, archive IAM template | Effective grants, MFA evidence, removal drills and support visits |
| CC7 detection and response                | Audit records, health checks and incident procedure                | Incident exercise, alert routing and follow-up verification       |
| CC8 change management                     | Local gates, versioned migrations and release switches             | Approved change records and rollback rehearsals                   |
| A1 availability                           | Capacity thresholds, 503 contract and archive restore test         | Measured recovery objectives, restore logs and device recovery    |
| C1 confidentiality                        | Private copies, policy controls and expiry settings                | Encryption, deletion and isolation evidence across vendors        |
| PI1 processing integrity                  | Bundle retry, checksum verification and completion marker          | Reconciliation of failed jobs and billing events                  |
| Privacy                                   | Erasure observations and breach procedure                          | Counsel-approved notices, consent, rights and retention evidence  |
