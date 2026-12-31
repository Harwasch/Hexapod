# Moving sign-in

**Keep the current service on.** No accounts have moved. Harrison should see a
rehearsal in both directions before approving the change.

## What people will notice

1. The website asks you to sign in again. Use a code sent to your email, or the
   Google account you already connected. Your places, teams and account stay
   together. Stop and contact support if they look different.
2. If you want a password, set one with an email code. We don't copy passwords.
   You can add a passkey or an authenticator app and save backup codes.
3. If Google or company sign-in needs connecting, prove your address, sign in
   the usual way, then confirm the connection with that provider. Changing your
   email takes a button press in **both** inboxes. Other devices sign out.
4. Each Owner needs a tested passkey before requiring either two-step or
   company sign-in. Check how many members still need to connect. A member
   who hasn't finished can still open their own account and other teams.
5. Existing phone apps can keep signing in during the move. New people join
   on the web. For deletion the phone may need to open the website so the
   person can sign in again and confirm. Test this on installed versions first.

## What can go wrong and how to go back

Missing mail, a missing Google connection or an untested company login can
leave someone unable to get in. Pause the move if anyone sees the wrong places,
can't get in or can't delete their account. Keep the old service available
until all supported phones have moved and the return rehearsal still passes.

After anyone has signed in, **pause access, run the return script and check
the result before turning off the new sign-in switch**. The script includes
new people and changed addresses. Deleted accounts stay deleted. Everyone
signs in again. Plan to use email codes and set passwords again. Only matching
previous Google connections remain. New connections, passkeys, backup codes,
two-step and company sign-in do not go back. The old service cannot enforce
the new team rules. Keep affected teams closed until their Owners approve.

The return option ends when we retire the old service or lose the ability to
update it safely. We tested with made-up accounts and a local copy of the
expected tables. **We haven't proved permission to write those tables on the
managed service.** If we cannot rehearse that step, do not start the move.

## Operator checklist

1. Restore a backup in isolation. Reconcile organizations and run their
   activation check. Apply 0078 and follow [service setup](../apps/auth/README.md).
   Freeze signups and identity changes for the snapshot. Keep registration
   **disabled at the old provider throughout overlap**, including implicit
   registration by code and social login. Verify this before launch. The API also
   refuses an unknown old principal with `join_on_web`. A matching email never
   joins two people. Keep old identity edits disabled. Revoke old access when
   an address changes or a deletion starts. Verify that old inboxes cannot
   regain access before reopening.
2. Use a protected stream with `old` and `next` HTTPS issuer origins and a
   `users` array in stable order. Each row needs the original `id`, lowercase
   `email`, boolean `emailVerified` and, if connected, the original Google
   subject as `google`. Export only these fields. Never export passwords,
   sessions, keys or codes. Disable query, parameter, URL and body logging.
   Give the offline process alone a short-lived `AUTH_MOVE_URL` with the
   needed rights and `AUTH_SELF_HOSTED=true`.
3. Feed the stream to `node apps/auth/move.mjs dry-run`, then `apply`, then
   `check`. A conflict rolls back the batch. Match each reported row number
   and reason to the protected input. An explicit top-level
   `"skip":{"neverOpened":true,"deleted":true}` can exclude either category
   independently. Review the skipped counts. Preserve the deletion hold and
   provide the cancellation path before excluding anyone. Resolve all other
   discrepancies. Compare IDs, owners, memberships, places and counts from both
   issuers. Never retry a collision as an address match.
4. With organizations enabled, configure both issuers and rehearse the
   `AUTH_SELF_HOSTED` release across service, API and web build. Keep `SSO`
   and `SCIM` off until independently approved. Check phone deletion with both
   issuers. A hosted session uses its original database login. A verified
   integer `auth_time` within five minutes works on the old issuer. We could
   not establish that deployed Neon tokens include it. Assume it is absent.
   Handle `delete_on_web` by opening the account deletion screen on the web,
   with a new login there. Never use token issue time. Key outages return 503
   with `Retry-After`. Retry without clearing the session.
5. Before use only, `node apps/auth/move.mjs rollback` with the original input
   undoes untouched imports. After use, stop writes and logins. Preserve both
   stores. Confirm the same database contains the expected `neon_auth` tables
   with compatible IDs and columns, intact issuer links and every active
   person represented. Resolve unverified addresses and users who haven't
   opened the app separately. Check for any deleted people or outstanding
   holds, including people excluded from import. Keep the old provider closed
   until their identities have been removed there too.
6. Feed just the two origins to `node apps/auth/move.mjs return-dry-run`,
   `return`, then `return-check`. The transaction preserves subjects, rebinds
   personal records, removes obsolete old credentials and sessions, and keeps
   the alias ledger. Check counts, tombstones and IDs independently. Drain
   outstanding bearers through expiry and clock tolerance. Switch
   `AUTH_SELF_HOSTED` off across the release, including its public build mirror,
   using the normal Pages build. Test old sign-in, deletion and team isolation
   before reopening. Leave additive schema and aliases in place.

Still to prove on the target setup are the real export, disabled registration,
return permissions and provider cache invalidation, phone and screen handoffs,
external provider revocation, mail delivery, final purge across both systems,
Pages capacity and database routing. See [ADR 0025](DECISIONS/0025-sign-in-runtime.md).
