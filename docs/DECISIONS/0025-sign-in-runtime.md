# ADR 0025 — Run Teloverse sign-in on Pages Functions with Workers Paid

**Status:** proposed · **Date:** 2026-12-30

## Decision

Choose Pages Functions on Workers Paid for [section 2](../ACCOUNTS.md#2-sign-in-service).
One Better Auth handler ran with all the requested plugins together, including signed SAML,
on both local workerd and Node. Pages keeps the first-party cookie and avoids another
service. **Rule out Workers Free** on CPU. If Paid is unavailable or a staging run fails
the resource or database checks below, put the same handler on a small Node service on
Fly behind a same-origin, fixed-upstream Pages proxy.

This proof changes no application code or configuration. Keep Neon Auth as the default.
No provider account, plan or deployment was used.

## Local evidence

The throwaway scripts and lockfile live in `$PIECE/work` outside the repository. From
there, with the proof environment set (repository root, scratch and browser paths,
Postgres tools and assigned ports), `heavy ./run pages` and `heavy ./run node` produced `../pages-final.log` and
`../node-final.log` respectively. **25 checks passed on each, zero failed.** Both ran
`flows.mjs` over HTTP against `service.mjs`. The Pages wrapper used local
`wrangler pages dev static --ip 127.0.0.1 --port "$E2E_PORT" --inspector-port 0 --compatibility-date 2026-09-01 --compatibility-flags nodejs_compat --log-level error`.
Node used `node node.mjs`. Each run started with a clean `auth` schema, migrated
15 tables under a dedicated login on PostgreSQL 18.6 and stopped the cluster afterward.

Both columns refer to those logs. “Change” means works with the configuration or
integration in the evidence column. All providers and inboxes were local fixtures.

| Feature                                                                      | Pages  | Node   | Evidence                                                                                                                                                                                                                            |
| ---------------------------------------------------------------------------- | ------ | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Email code](https://better-auth.com/docs/plugins/email-otp)                 | Works  | Works  | Hashed OTP, sign-in, same code refused in a new client                                                                                                                                                                              |
| Password                                                                     | Works  | Works  | Signup and login, foreign POST origin refused                                                                                                                                                                                       |
| [Breached passwords](https://better-auth.com/docs/plugins/have-i-been-pwned) | Change | Change | Enabled plugin, mocked range response blocked a match on signup and allowed a miss                                                                                                                                                  |
| [Two-step login](https://better-auth.com/docs/plugins/2fa)                   | Works  | Works  | Enrolled TOTP, password challenge without a session, wrong code refused, app and backup logins, reused backup refused                                                                                                               |
| [Passkeys](https://better-auth.com/docs/plugins/passkey)                     | Works  | Works  | Chromium 153 virtual CTAP2 authenticator, resident credential with user verification, cleared cookies, authenticated as original user                                                                                               |
| Sessions                                                                     | Works  | Works  | Listed two, revoked one, other remained. List refused a 301-second-old session with `freshAge: 300`                                                                                                                                 |
| [Email change](https://better-auth.com/docs/concepts/users-accounts)         | Change | Change | Verified starting address, both mail callbacks configured. Old confirmation triggered second email. Address changed only after second link                                                                                          |
| Password change and delete                                                   | Change | Change | `revokeOtherSessions: true` ended the other login. Enabled deletion removed the test user and ended the session                                                                                                                     |
| [OIDC](https://better-auth.com/docs/plugins/sso/oidc)                        | Works  | Works  | Code, PKCE, signed ID token, JWKS, UserInfo and expected session                                                                                                                                                                    |
| [SAML](https://better-auth.com/docs/plugins/sso/saml-security)               | Works  | Works  | SP request, RSA-SHA256 signed assertion, POST to ACS, expected session. External return URL refused                                                                                                                                 |
| SAML refusals                                                                | Works  | Works  | Tampered, wrapped (second assertion), wrong audience, expired and replayed responses each redirected to an error, issued no session and left the count unchanged. Two simultaneous submissions produced one session                 |
| [SCIM](https://better-auth.com/docs/plugins/scim)                            | Works  | Works  | Missing bearer refused. Created user (201), signed in, patched active to false, read back inactive and confirmed loss of that session with one directory source                                                                     |
| [JWT and JWKS](https://better-auth.com/docs/plugins/jwt)                     | Change | Change | `check.py` sent the real JWT through `app.services.customer_auth.claims_of` with live local JWKS. Checked user ID, email, boolean verified, origin issuer and audience, 900-second lifetime. Wrong issuer and audience each refused |

`node off.mjs` → `../off.log` compared the proof dispatcher with the unmodified
`functions/neon-auth/[[path]].js` against a fake upstream. Unset and false
`AUTH_SELF_HOSTED` matched for session GET, code POST and an unknown route.
`node checks.mjs` → `../switch.log` checked absent and false `SSO` and `SCIM` on three
routes. These 12 cases cover the scratch switches only.

## Runtime limits

[Pages Functions](https://developers.cloudflare.com/pages/platform/limits/#functions)
use the [Workers budgets](https://developers.cloudflare.com/workers/platform/limits/).
Free allows 10 ms of CPU per HTTP request. Paid defaults to 30 seconds and allows up to
five minutes. The published bundle limit is 64 MiB **uncompressed** on both plans,
with no separate gzip ceiling.

| Local CPU per operation                  | workerd |  Node |
| ---------------------------------------- | ------: | ----: |
| Default scrypt hash (N 16384, r 16, p 1) |   66 ms | 82 ms |
| Valid SAML assertion consumer request    |   60 ms | 72 ms |

After one warmup, `driver.mjs` summed process user and system CPU over five serial
calls (100 ticks/s), including both local workerd processes, excluding the driver,
IdP and database. The hash route called the library directly. The ACS measurement
includes signature, binding, time and replay checks and session creation, with signed
inputs prepared beforehand. Cloudflare meters CPU separately. These estimates support plan selection only.

`heavy ./build` → `../size.log`, `../meta.json` ran `wrangler pages functions build`
with the same compatibility settings, both existing Functions and the probe, empty
runtime settings and no minification. One script measured **5,695,163 bytes** raw and
**1,020,911 bytes** with `gzip -9nc`. [Node compatibility](https://developers.cloudflare.com/workers/runtime-apis/nodejs/)
is already enabled by the site's compatibility date. The bundle selected
`@better-auth/utils/dist/password.node.mjs` (Node crypto scrypt). Imports include
crypto and X.509, async hooks, zlib, streams, events, net, TLS, DNS and DNS promises,
path, URL, string decoder, util and util/types. The manifest includes optional
`pg-native`. The tested JS driver included `pg-cloudflare` and Cloudflare sockets.

A request-scoped [pg pool](https://better-auth.com/docs/adapters/postgresql) capped
at two used direct loopback TCP and the role's `search_path=auth`. Two concurrent
probes saw distinct backend IDs and the expected role and schema. No tagged
connections remained at teardown. For production, use a dedicated
[Hyperdrive binding](https://developers.cloudflare.com/hyperdrive/examples/connect-to-postgres/postgres-drivers-and-libraries/node-postgres/)
with [query caching disabled](https://developers.cloudflare.com/hyperdrive/concepts/query-caching/),
TLS, least privilege and a separate migration grant. Validate schema selection and
atomic writes under [transaction pooling](https://developers.cloudflare.com/hyperdrive/concepts/connection-pooling/).

Before enabling, measure deployed startup (1 second limit), CPU, concurrent scrypt
memory (128 MB per isolate), outbound connections (six per request), database latency,
pool saturation and cost. Repeat replay and revocation races across isolates. Verify
real HTTPS redirects, cross-site SAML POST, cookies, device passkeys and key rotation.
Local execution cannot establish any of these production results.

## Integration still required

- Keep the Neon route, cookie namespace, client and verifier unchanged when off.
  When on, use separate same-origin auth routes with host-only secure cookies, explicit
  method and origin rules, no caching and narrowly scoped callback exceptions.
  `apps/web/src/scene/account.ts` expects a JWT in `session.token`. Both probes got
  a different opaque value there. Read `set-auth-jwt` on refresh or use `/token`.
  Configure `jwks.jwksPath` as `/.well-known/jwks.json` below the auth base, pin issuer
  and audience, and explicitly project `email` and boolean `emailVerified` with
  `definePayload`. Require literal true to trust the address. Keep proof-only routes,
  generated fixtures and mock transports out of the deployed bundle.
- During migration, select only configured issuer, audience and JWKS tuples and verify
  with that issuer's keys. Retain the old issuer for installed phones. Import users
  with unchanged IDs, verification state and provider subject links. The API hashes
  issuer and subject together, so add unique aliases for both principals to one person.
  Dry-run, reject collisions, reconcile counts and ownership, then test repeat import,
  rollback and reset-free code and Google access. Never merge on email alone.
- Exercise live [Google](https://better-auth.com/docs/authentication/google) and
  [Apple](https://better-auth.com/docs/authentication/apple) callbacks separately.
  Use one sender interface with a development console receipt and an in-memory test
  inbox, a configured delivery provider and no codes, links or tokens in logs.
  Add shared atomic [limits](https://better-auth.com/docs/concepts/rate-limit)
  by normalized address and trusted client IP. The probe disabled throttling.
- Require a verified old address and both mail callbacks. Force other-session
  revocation on the server. Test the breach check on every password write and
  fail closed on lookup failure. Reserve hard deletion for the erasure workflow.
  [Session freshness](https://better-auth.com/docs/concepts/session-management)
  applies only where checked. Require server-recorded authentication within five
  minutes for deletion, both changes, disabling two-step and ownership transfer.
  A refreshed JWT or rotated cookie must never restart that clock.
- Enforce required two-step or company login for verified domains on every login
  method and organization switch. Record
  factor and provider evidence, require verified domains, bind SSO identities to
  stable provider subjects and retain database-backed SAML replay checks. Require
  each Owner to enroll and test an independent recovery login such as a personal
  passkey before enforcing SSO. Prevent removal of the last independent method.
- The pinned SCIM plugin deletes sessions when **all** sources become inactive.
  Use its transaction-bound `projection.reconcileUser` to remove affected membership,
  revoke sessions even with another active source and record revocation for issued
  JWTs. Check live membership and revocation at the API on every request. Serialize
  with concurrent sign-in, preserve places and test last-Owner handling. Give the
  auth role only a narrow transactional interface to membership and revocation data.

## Pins and security review

`package-lock.json` and `../versions.txt` record the proof dependencies. MIT covers
`better-auth`, `@better-auth/{passkey,sso,scim}` 1.7.32, `@better-auth/utils` 0.5.3,
SimpleWebAuthn server 13.3.3, pg 8.23.1, pg-cloudflare 1.4.1, Kysely 0.29.10,
samlify 2.15.1, xml-crypto 6.4.0, fast-xml-parser 5.12.2, @xmldom/xmldom 0.9.12
and 0.8.15, jose 6.3.1 and otpauth 9.6.0. Node was 22.23.3. Wrangler 4.177.0
is MIT or Apache-2.0. Workerd 1.20261217.1 and Playwright 1.66.1 are Apache-2.0.

`npm audit --json` → `../audit.json` reported zero known findings for this lockfile.
Reviewed earlier advisories include [email OTP](https://github.com/advisories/GHSA-h437-rmrq-g8w5),
[passkeys](https://github.com/advisories/GHSA-4vcf-q4xf-f48m),
[SSO](https://github.com/better-auth/better-auth/security/advisories/GHSA-prpr-5gj3-qqhg),
[SCIM](https://github.com/advisories/GHSA-rjg6-39jm-rgg4),
[samlify wrapping](https://github.com/advisories/GHSA-r683-v43c-6xqv),
[attribute encoding](https://github.com/advisories/GHSA-34r5-q4jw-r36m)
and xml-crypto [references](https://github.com/advisories/GHSA-9p8x-f768-wp2g)
and [digests](https://github.com/advisories/GHSA-x3m8-899r-f7c3).
Recheck the resolved production tree and rerun the refusal cases on every upgrade.
