# Sign-in service

Start with [the move and rollback checklist](../../docs/SIGN_IN_MOVE.md).
The existing Neon route and client stay separate. Both runtimes call the same
`dispatch` function under `/auth/`. The web team supplies the scene callbacks to
`hostedSignIn` in `apps/web/src/account/signIn.ts`, including age and identity
checks before accepting a renewed bearer. Never persist the bearer in the browser.

## Database

1. Run the application's Alembic migrations including 0078. Use separate logins
   `app_runtime`, `signin_migrator` and `signin_runtime` without role memberships,
   superuser, role creation or RLS bypass. Keep the usual application grants
   on `app_runtime` only. Check for and remove any inherited or public grants to
   application tables before adding the service.
2. As the schema administrator, run
   `CREATE SCHEMA auth AUTHORIZATION signin_migrator` and apply `bootstrap.sql`.
   It also revokes public schema creation and sets the two auth roles' search
   paths. Review the impact on other users of that database first.
3. Set `AUTH_MIGRATION_URL` for the migrator only and run
   `pnpm --filter @twin/auth migrate`. It locks and checks the numbered SQL history.
   The runtime needs a fresh connection as `signin_runtime`, never either migrator.
   Leave query and parameter logging off.
4. App transactions can call `auth.end_sessions(person_uuid)` and, after the
   seven-day hold, `auth.erase_user(person_uuid)`. Call erasure before purging
   the person. Revoke external provider grants separately. Identity tombstones
   must survive to prevent resurrection during the issuer overlap.

## Private configuration

- Set `AUTH_ORIGIN` to the exact HTTPS site origin, `AUTH_SECRET` to a stable
  high-entropy secret of at least 32 characters and `AUTH_DB` to a Hyperdrive
  binding with query caching disabled. The direct connection alternative is
  `AUTH_DATABASE_URL`. Verify that pooling preserves the role's search path.
  The Node fallback runs with `pnpm --filter @twin/auth start` behind the same
  origin. Set `PORT` and `AUTH_BIND` as appropriate.
- Limits count each visitor. The Pages function takes the address Cloudflare
  sets. If a site function passes requests on to the Node service or the API,
  build its headers with `through` from `visitor.mjs` and give both ends the
  same secret of at least 32 characters: `AUTH_PROXY_SECRET` for the function
  and Node, `API_SITE_PROXY_SECRET` for the API. Without it both count the peer
  address, so everyone behind the proxy shares one limit.
- Supply `AUTH_MAIL_URL` and `AUTH_MAIL_SECRET` for an HTTPS gateway accepting
  bearer-authenticated JSON with `email`, `type` and either `otp` or `url`.
  Disable message and URL logging throughout. On loopback only,
  `AUTH_MAIL=console` reports a delivery attempt without sending anything.
  Password writes need access to the Have I Been Pwned password range service.
- `AUTH_SOCIAL` is a JSON object of Better Auth Google and Apple options.
  Register the site's `/auth/callback/google` and `/auth/callback/apple`.
  Keep the Apple client secret current.
  List just the enabled provider names in the comma-separated public web setting
  `VITE_AUTH_SOCIAL`. Never copy provider credentials into the web settings.
- Enable `SSO` and `SCIM` independently with the literal `true`. Operators verify
  domain control and plan eligibility first. Bind one account's `signin_policy`
  to its `entitled_plan`, lowercase `verified_domain`, unique `provider` and
  optional unique `directory`. Never reuse an identifier for another tenant.
  `AUTH_SSO` is a Better Auth defaultSSO JSON array with `providerId`, `domain`
  and either `oidcConfig` or `samlConfig`. Require HTTPS endpoints, explicit
  SAML audience, pinned certificate, signed assertion and a signed
  `mapping.emailVerified` attribute. OIDC needs PKCE and verified email.
  No implicit linking by address. Check existing account bindings before
  requiring company login.
  If the company name is public, list its `id` (the provider ID), `name` and exact
  HTTPS provider `origin` in the public `VITE_COMPANY_LOGINS` JSON array. The web
  client uses this list only with `VITE_SSO` enabled.
- `AUTH_DIRECTORY` is a JSON array of `id` and random bearer `token` pairs.
  Use `/auth/scim/v2/Users`. Provisioning alone grants no membership.
  Removal of the final Owner marks the team for staff. A new invitation or directory
  entry made after the removal clears its `signin_removed` record. Joining the team
  always takes an invitation. The usual Okta and Entra requests work; map only the
  company address, since other attributes are dropped and other domains refused.
- API `AUTH_ISSUERS` is a JSON array of unique `issuer`, `audience`, `jwks`
  entries. Mark exactly one `hosted: true`. Its issuer and audience both equal
  the site origin, with keys at `/auth/.well-known/jwks.json`. Use the actual
  Neon values for the other entry. Set `ORGANIZATIONS` on the API, then
  `AUTH_SELF_HOSTED=true` on service and API. The public boolean switches
  `VITE_ORGANIZATIONS`, `VITE_AUTH_SELF_HOSTED`, `VITE_SSO` and `VITE_SCIM`
  belong in the client alongside the public provider lists. Turn off mandatory company login before retiring
  its provider. Removing the provider does not relax an existing team policy.

## Local checks

Run `pnpm --filter @twin/auth test`. For each integration run, use a new
disposable loopback database named with prefix `signin_test_`, upgraded through
0078, with the three roles above. Give the harness its local administrator URL
as `AUTH_TEST_DATABASE_URL` and a private `E2E_PORT`. The harness needs local
trust for those roles, the API virtual environment, OpenSSL and Playwright
Chromium. Run `pnpm --filter @twin/auth integration node`, then repeat with
`pages` in a second clean database. The entry points under `test/` use a local
mailbox and substitute local identity and password range responses. Keep them
out of production bundles.

`test/local.mjs` starts workerd with Wrangler's local trace store switched off
(`X_LOCAL_OBSERVABILITY=false`). That store flushes to disk on the thread that
answers, so a busy disk could hold every request past a flow's limit. Use the same
setting for any other timing on a local workerd.

## Opt-in Pages build

The standard Pages build is unchanged. It includes neither this service nor a Node
compatibility flag. For an approved hosted build, build the web app with its public
switches, then run `AUTH_SELF_HOSTED=true node apps/auth/stage.mjs <new-directory>`
from the repository root. Use an empty destination path outside the checkout on
the same machine. The staged project links to the built web files and service,
copies the existing Functions and adds the same-origin auth route. Its local
Wrangler configuration enables `nodejs_compat` for pg and SAML. The regular
workflow does not select this project. Coordinate the staged configuration,
bindings and release procedure before switching. Return to the normal project
for the off build.

## Local browser journey

Use a fresh disposable loopback database named with the `signin_test_` prefix.
Apply the API migrations and the sign-in bootstrap and migrations as for the
sign-in tests. Set `AUTH_TEST_DATABASE_URL` to the local owner connection
without a password, `E2E_PORT` to the assigned port and `TMPDIR` to a private
directory. From `apps/web`, run `node e2e/account.journey.mjs all` with Chromium
and WebKit installed. The test starts both services locally and uses the
console mail sender with an in-memory inbox. It simulates storage and the
completion of a camera recording and checks the queued build in Postgres.

## Scheduled deletion

Run `node erase.mjs` on a private schedule before account retention. Use
the sign-in runtime connection in `AUTH_DATABASE_URL` and the service's
`AUTH_SECRET`. Match `ORGANIZATIONS`, `AUTH_SELF_HOSTED`, `DATA_EXPORT`
and `BILLING` across services. Keep `APPLE_CLIENT_ID` and
`APPLE_CLIENT_SECRET` current when accepting Apple logins. Verify that the
worker can reach the revocation service before enabling deletion. A failed
run leaves the grant queued. Alert the operator on a nonzero exit and retry.
Verify the deletion receipt and completion notice after the next retention
pass. Disabling new registrations must leave this schedule running until
outstanding requests are complete.
