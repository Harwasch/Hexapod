# Opening Teloverse accounts

## First release with every switch off

1. **Approve the database plan, spending limit and backup.** Book a quiet time between backups. Restore a private copy. Check owners and play a recording.
2. **Rehearse the upgrade and return on that copy.** Keep `codex/accounts-way-back` ready. It contains the previous release with the new database installer. Ask the operator to pause separate reporting tools until they can reconnect. Use a direct connection. Upgrade from 0091 through 0077 to 0083. Both installers must include the identical 0083 migration once it is live. Keep test traffic running and measure the longest pause. Proceed only if every write succeeds and the pause stays under one second. If a query or backup blocks the upgrade, let it finish and retry. From the first step onward, use only this release or the prepared return branch. Compare account, place and recording counts. Open and save a place with the previous release.
3. **Repeat the upgrade, then replace the API, workers and website in order.** Keep the current sign-in service. Leave the new service stopped and row policies uninstalled. Check a visitor scan, sign-in, upload, playback and the old admin page. If any check fails, restore the previous website. Deploy the prepared branch for the API and workers with the usual `alembic upgrade head`. Leave the tables in place. After a return, have the operator run the cleanup below after each deletion pass until the new workers are back. Repeat the checks. Before any database downgrade, stop writes and remove row policies.
4. **What people see.** Sign-in, places and prices stay the same. No new menu, email challenge, consent prompt, staff console or legal pages. Nobody moves accounts. The database links accounts to their owners. Deleted visits can disappear from history, evidence and camera lists. The scene page downloads more code. The admin page loads less at first. Local comparisons covered seven pages and seven signed-in routes. They cannot establish the result on the live site or every phone.

<details>
<summary>Step 2 · Operator rehearsal</summary>

The pinned script covers the steps through 0082. Before enabling Teams, repeat the return drill with both installers at `0083_shared_guard`. Keep 0083 installed throughout any return. Check that a personal deletion completes, a shared home stays available to its members, and a pending team stays intact through two retention passes. Resume team deletion with the current workers. The return runtime supports personal deletion only. A shared-home deletion is refused by the database and that runtime can report a server error.

Use a private PostgreSQL 18 restore at `0091_photo_poses`. Stop other clients and jobs. Use the joined checkout with its API environment and a separate return checkout at `352d14516`. Set `RELEASE` to the full commit ID approved for release. The joined checkout must be at that commit and include the joined history. Keep both checkouts clean, including untracked files in the paths being rehearsed.

Set `COPY_HOST` and `LIVE_HOST` to the exact direct hostnames. Supply the copy’s PostgreSQL URL in `COPY_DATABASE_URL` or put it alone in a private file with mode 600 and set `COPY_DATABASE_FILE` to its path. Require TLS on remote connections. Set `WAY_BACK` to the return checkout and `STATE` to a new file path in a private directory outside the repository. From the joined checkout run

```sh
apps/api/.venv/bin/python -IB scripts/accounts-rehearsal . "$WAY_BACK" "$RELEASE" "$STATE"
```

The upgrade stays on the copy. The test places roll back. Cleanup only counts rows. Keep the final JSON line. Proceed only on a pass with no probe errors and both maximum pauses under one second. To continue after an interruption, repeat with `--resume` and the same state file. If the upgrade timing is incomplete, repeat on a fresh restore.

</details>

<details>
<summary>Step 3 · Cleanup after a return</summary>

Run as the database owner with writes paused. Keep the deletion receipts.

```sql
DELETE FROM people p USING accounts a, deletion_receipts r
WHERE p.legacy_account_id = a.id AND p.last_account_id = a.id
  AND a.kind = 'personal'
  AND a.principal_id IS NULL AND a.email IS NULL
  AND r.owner_id = a.id AND r.subject_id = a.id
  AND r.subject = 'account' AND r.requested_at = a.deleted_at
  AND NOT EXISTS (SELECT FROM accounts WHERE principal_id = p.principal_id)
  AND NOT EXISTS (SELECT FROM memberships WHERE person_id = p.id AND account_id <> a.id)
  AND NOT EXISTS (SELECT FROM staff WHERE person_id = p.id)
  AND NOT EXISTS (SELECT FROM account_erasures WHERE person_id = p.id)
  AND NOT EXISTS (SELECT FROM signin_links WHERE person_id = p.id);
```

</details>

## Later releases

Approve one row at a time. Rebuild the website for public settings. Keep keys private. Server tests turn on features separately. The full server suite has not run with every feature on. Check sign-in, the browser journey and database isolation together before launch. Each row still needs its real check.

For Teams, set the repository variable `STAGING_VITE_ORGANIZATIONS` to `true` on the test copy, then `VITE_ORGANIZATIONS` to `true` for live after verification. Deploy both the API and website each time. Each workflow uses that one variable for Fly’s `ORGANIZATIONS` and the web build’s `VITE_ORGANIZATIONS`. Leave any separate Fly override unset. Both sites use the sign-in service from `CUSTOMER_AUTH_BASE_URL` in `fly.toml`. Set the mail settings on each API with its own website origin. To turn Teams off, remove the variable and redeploy both.

<details>
<summary>Teams · Going live without the test copy</summary>

1. Run **Deploy** with the target `preflight` on the Teams commit. It makes a fresh backup, restores it and rehearses 0083.
2. Run **Production corrections** with `sync-organizations`, first without `apply`. Unbound keys stop working once Teams is on, so name them first. Then run it with `apply`, and once more without. It must show 0 pending.
3. Set `VITE_ORGANIZATIONS` to `true`. Deploy the API, run the access check, then deploy the website. If someone signed up between steps 2 and 3, the API refuses to start. Remove the variable, deploy the API again and repeat from step 2.
4. Follow **Check** below on the live site. Invitations need the mail settings on `twin-api`.

**Way back.** Remove `VITE_ORGANIZATIONS`, then deploy the API and website again from the same commit. If the code itself is at fault, use `claude/accounts-teams-way-back`, which carries 0083, and keep Teams off on it.

</details>

<details>
<summary>Teams · One real sign-in on the test copy</summary>

Do this before Teams goes live. It uses the real sign-in service, so the test person becomes a real sign-in. Places and teams stay in the test copy’s own database. Use an address made for testing, and a second one for the invitation.

**Provide first**

1. The test copy itself. Follow [Setting it up (once)](OPERATIONS.md#setting-it-up-once): the Fly organization, an empty database branch, the two storage buckets and every `STAGING_*` setting listed there.
2. Its web address, `https://staging.<project>.pages.dev`, in `STAGING_API_CORS_ORIGINS` and in the sign-in service’s trusted domains. Without the second, sign-in answers `INVALID_ORIGIN` and codes answer “Service unavailable”. Adding a trusted domain changes the live sign-in service.
3. A mail service for invitations, with its user name and password. The API connects with implicit TLS, usually on port 465. Sign-in codes do not need it. The sign-in service sends those.

**Switch on**

1. Create the variable `STAGING_VITE_ORGANIZATIONS` with the value `true`. Leave `VITE_ORGANIZATIONS` unset.
2. Run **Deploy** with the target `staging` on the Teams branch. The first run creates the API app. Without the settings in the next step, codes and invitations fail and everything else works.
3. Give the API its own address and mail settings, then let it restart:

   ```sh
   fly secrets set --app twin-api-staging \
     PUBLIC_WEB_BASE=https://staging.<project>.pages.dev \
     INVITE_SMTP_HOST=<host> INVITE_SMTP_PORT=465 INVITE_FROM=<sender> \
     INVITE_SMTP_USER=<user> INVITE_SMTP_PASSWORD=<password>
   ```

4. Check `https://twin-api-staging.fly.dev/api/v1/health`. Open the test site in a private window.

**Check**

1. Sign in with the emailed code. The private home opens and the account menu offers a new team.
2. Create a team. Enter the new emailed code when asked. The team opens.
3. Enter a wrong code once. It says “Wrong code” and nothing changes.
4. Invite the second address. Accept from that mail in another private window. Both people see the team’s place, and neither sees the other’s home.
5. Remove the second person. Only removing an Owner asks for a code. Their next page load no longer finds the team.
6. Delete the team. Try the code from step 2 first, which is refused, then enter the new one.
7. Close the first window, open the site again and confirm that the home is still there.

**Way back.** Remove `STAGING_VITE_ORGANIZATIONS` and deploy `staging` again. Remove the trusted domain and the two test people from the sign-in service.

</details>

| Step and what you provide                                                                                                               | Settings                                                                                                                                             | Evidence and check before continuing                                                                                                  | Way back                                                                 |
| --------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| Backups and alerts. Approve separate storage and an on-call person.                                                                     | `OPS_ARCHIVE` `OPS_WATCH` `DATABASE_OUTAGES`                                                                                                         | Local recovery tests only. [Restore](ACCOUNT_OPERATIONS.md), replay deletions and receive an alert.                                   | Resume the old schedule.                                                 |
| Teams. Provide a sender and confirm owners.                                                                                             | `ORGANIZATIONS` `VITE_ORGANIZATIONS` `INVITE_SMTP_HOST` `INVITE_SMTP_PORT` `INVITE_FROM` `INVITE_SMTP_USER` `INVITE_SMTP_PASSWORD` `PUBLIC_WEB_BASE` | Local invitations. Pause changes, [match owners](ACCOUNTS_API.md) until none are pending. Invite and remove a colleague by real mail. | Switch teams off. Keep records.                                          |
| Sign-in rehearsal. Supply mail and login accounts and keys.                                                                             | `AUTH_MIGRATION_URL` `AUTH_DATABASE_URL` `AUTH_ORIGIN` `AUTH_SECRET` `AUTH_MAIL_URL` `AUTH_MAIL_SECRET`                                              | Local flows. Install the separate sign-in tables. Time a private [move and return](SIGN_IN_MOVE.md) with real providers.              | Discard the copy.                                                        |
| Sign-in move. Approve downtime and tell people to sign in again.                                                                        | `AUTH_MOVE_URL` `AUTH_ISSUERS` `AUTH_SELF_HOSTED` `VITE_AUTH_SELF_HOSTED` `VITE_AUTH_SOCIAL`                                                         | Passwords do not move. Test old places, phone, email codes and recovery.                                                              | Close access. Run the rehearsed return. New passkeys and links are lost. |
| Privacy. Update phones to the new app first. Approve each processor and retention period. Start cleanup workers with the same switches. | `DATA_EXPORT` `VITE_DATA_EXPORT` `RECORDING_VERSION` `PROVIDER_VERSION` `OPENAI_VERSION` `DRAW_PROVIDER_VERSION`                                     | Local files. Download an archive, cancel one deletion and verify another after seven days.                                            | Stop new requests. Keep cancellation and cleanup running.                |
| Legal. Obtain [counsel’s approval](legal/README.md) and a monitored contact.                                                            | `LEGAL_APPROVAL` `LEGAL_VERSION` `LEGAL_REVIEW` `LEGAL_LIVE` `VITE_LEGAL_LIVE` `TERMS_VERSION` `PRIVACY_VERSION`                                     | Drafts only. Publish pages first. Match versions and confirm one request to agree.                                                    | Restore approved pages and versions.                                     |
| Test payments. Choose prices, taxes and refund terms. Supply Stripe test keys.                                                          | `BILLING` `VITE_BILLING` `BILLING_PLANS` `BILLING_RETURN_URL` `STRIPE_SECRET_KEY` `STRIPE_WEBHOOK_SECRET`                                            | Simulated bills. [Check](BILLING.md) payment, late payment, cancellation and refund in Stripe test mode.                              | Disable test billing.                                                    |
| Live payments. Verify the merchant and payout accounts. Replace test keys and prices.                                                   | `BILLING_LIVE` `BILLING` `VITE_BILLING`                                                                                                              | No live charges tested. Match an approved purchase and refund to their invoice.                                                       | Close checkout. Reconcile existing bills.                                |
| Company login, then directories. Supply a verified domain and provider keys.                                                            | `SSO` `AUTH_SSO` `VITE_SSO` `VITE_COMPANY_LOGINS` `SCIM` `AUTH_DIRECTORY` `VITE_SCIM`                                                                | Local provider. Test each Owner’s passkey and a real directory removal.                                                               | Relax mandatory login first. Disconnect the directory and provider.      |
| Staff. Choose roles and independent service keys.                                                                                       | `API_SERVICE_KEYS` `STAFF_LOGIN`                                                                                                                     | Local roles. Check two-step login and that support cannot refund.                                                                     | Close the console and revoke sessions.                                   |
| Browser policy. Approve trusted sites. Report first, then enforce.                                                                      | `CSP_ORIGINS` `CSP_REPORTS` `CSP_MODE` `DOCS_CSP`                                                                                                    | Local pages only. Check live sign-in, scans, maps and payment reports.                                                                | Resume reporting and republish.                                          |
| Database isolation. Approve separate roles. Install [row policies](ACCOUNT_OPERATIONS.md) first.                                        | `TENANT_RLS`                                                                                                                                         | Local database. Check unrelated teams, shares, workers and billing on the upgraded copy.                                              | Switch off. Let requests finish before removal.                          |
