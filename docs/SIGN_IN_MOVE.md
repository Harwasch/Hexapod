# Moving sign-in

**Keep the current service on.** No accounts have moved. Harrison should see a
rehearsal in both directions before approving the change.

## What people will notice

1. The website asks you to sign in again, with a code sent to your email (now
   **eight digits**) or the Google account you already connected. Your places,
   teams and account stay together. Contact support if they look different.
2. Passwords aren't copied. Set one with an email code. You can add a passkey or
   an authenticator app and save backup codes.
3. To connect Google, Apple or a company login, prove your address, sign in, then
   confirm with that provider. Apple's hidden addresses can't be matched. Changing
   your email takes a button press in **both** inboxes within five minutes.
4. Each Owner needs a tested passkey before requiring two-step or company
   sign-in. A member who hasn't finished can still open their own account.
5. **The old way in stays open during the move.** Old passwords and phone apps keep
   working, without two-step, until that person changes their password or email
   or turns on two-step. Then an old phone app needs the update. New people join
   on the web, and deleting an account may send a phone to the website.
6. A stranger can use up an address's email codes for a day. That blocks codes
   only in a browser the person hasn't used before. Their usual browser, a
   passkey, a password, Google and company login keep working.

## What can go wrong and how to go back

Missing mail, a missing Google connection or an untested company login can keep
someone out. Stop the move if anyone sees the wrong places or can't get in.

**Going back shuts everyone out for a while.** The person running the move, with
the database rights for it, closes the site and all sign-in, runs the return
script, checks its counts, then turns the old service back on. We don't know yet
how long that takes. A full practice run, there and back on a copy, must time it
first. Afterwards everyone signs in again, with an email code or by setting a
password again.

- **Kept:** places, scans and teams made meanwhile, new people and changed
  addresses, also when two people swapped or reused one. Deletions stay.
- **Lost:** new Google, Apple and company connections, passkeys, backup codes and
  two-step. The old service can't enforce the new team rules, so those teams stay
  closed until their Owners agree.

Going back stops being possible when we retire the old service. So far we tested
with made-up accounts and a local copy of its tables. **We haven't proved that we
may write to the real ones.** If we can't practise that, don't start the move.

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
   provide the cancellation path before excluding anyone. `apply` records the IDs
   it leaves out, so the return can set those old rows aside. Resolve all other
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
   with compatible IDs (text or `uuid`) and columns, intact issuer links and every
   active person represented. Unverified leftovers at the old service don't stop
   the return: they give up an address that a verified person now holds. Check for any deleted people or outstanding
   holds, including people excluded from import. Keep the old provider closed
   until their identities have been removed there too.
6. Feed just the two origins to `node apps/auth/move.mjs return-dry-run`,
   `return`, then `return-check`. Addresses are first set aside, then given to their
   present holders, so reused and swapped ones don't collide. A refusal names the
   subject ID, so keep the output protected. The transaction preserves subjects, rebinds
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
