# Moving sign-in

**Leave it off until Harrison approves a rehearsal.** The default is still Neon.
No accounts have been moved.

## What people would see

1. Sign in again on the web. Existing browser cookies stay with the old service.
   Use an email code or the same Google account. Neither needs a password reset.
   Google needs its original provider subject in the import.
2. To use a password, set a new one with an email code. We do not copy passwords.
   Set up two-step login and passkeys again. Keep backup codes somewhere safe.
3. Check that the same places and teams appear. Installed apps can keep using the old
   issuer during the overlap. Sensitive changes need a new sign-in within five minutes.
   Each Owner must sign in with a passkey before the team requires company login.

## Rehearse before switching

- Start with a restored copy, a backup and a count of people by issuer. Confirm the
  organization backfill, then apply API migration 0078. Follow the
  [service setup](../apps/auth/README.md). Keep signups and identity edits paused
  across both services while taking the final snapshot and checking it.
- Give the offline importer a protected stream of JSON with `old` and `next` issuer
  origins and `users`. Each row needs the original `id`, lowercase `email`, boolean
  `emailVerified` and, for Google, `google` (provider subject). Never paste the export
  into a command, log or ticket. Use a temporary migration connection with access
  to both schemas. Set `AUTH_MOVE_URL` and `AUTH_SELF_HOSTED=true` for that process alone.
- Feed the same snapshot to `node apps/auth/move.mjs dry-run`, then `apply`, then
  `check`. Compare counts and sample the same person, team and places from both issuers.
  Stop on differences. Each user keeps their ID. An address alone never links people.
- Enable organizations first. Configure both issuers on the API, then enable
  `AUTH_SELF_HOSTED` on the service and API before switching the web client.
  Keep SSO and SCIM off until their separate acceptance checks pass. Retire the old
  issuer only after phone upgrades and a final reconciliation.

## Way back

Before use, feed the snapshot to `node apps/auth/move.mjs rollback`. It refuses changed
or active records. After use, pause traffic and preserve both stores. Reconcile new
accounts, email changes, deletions, team policies and revocations before returning
to Neon. Turn off the web switch, restore the Neon-only API and disable the service.
Verify access and removals before reopening. Leave the additive tables in place.

Local tests use made-up users, fake providers and captured mail. Still to prove are
the real export, phone continuity, screen integration, delivery, external providers,
privacy purge, rollback after live writes and deployed Pages capacity and database
routing. See [ADR 0025](DECISIONS/0025-sign-in-runtime.md).
