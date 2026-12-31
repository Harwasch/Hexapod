# Opening Teloverse accounts

## First release with every switch off

1. **Approve the database plan, payment limit and backup.** Book a quiet period. Have the operator restore a fresh copy in private, check ownership and play a recording. Keep the existing backups running.
2. **Upgrade the database first.** Start at 0091. Apply 0077 through 0082 in order. Keep the current sign-in service. Leave the new sign-in service stopped and the row policies uninstalled. Compare account, place and recording counts. Ask the operator to open and save a test place with the previous release.
3. **Replace the API, workers and website in that order.** Keep all new settings off. Check a visitor scan, sign-in, upload, playback and the old admin page. Stop on any difference. Restore the previous website, API and workers together. Leave the added tables in place.
4. **What people see today.** The same sign-in, places and prices. No new menu, email challenge, consent prompt, staff console or legal pages. Nobody moves accounts or needs a new password. The database gains records linking existing accounts to their owners. Local checks matched requests on seven pages and signed-in answers and query counts on seven routes. They cannot establish the result on the live site or every phone.

## Later releases

Approve one row at a time. The operator rebuilds the website for public settings. Keep keys private. Local checks use test accounts and substitutes. Each row still needs the real check shown.

| Step and what you provide | Settings | Evidence and check before continuing | Way back |
| --- | --- | --- | --- |
| Backups and alerts. Approve separate storage and an on-call person. | `OPS_ARCHIVE` `OPS_WATCH` `DATABASE_OUTAGES` | Local recovery tests only. [Restore](ACCOUNT_OPERATIONS.md), replay deletions and receive an alert. | Resume the old schedule. |
| Teams. Provide a sender and confirm owners. | `ORGANIZATIONS` `VITE_ORGANIZATIONS` `INVITE_SMTP_HOST` `INVITE_SMTP_PORT` `INVITE_FROM` `PUBLIC_WEB_BASE` | Local invitations. Pause changes, [match owners](ACCOUNTS_API.md) until none are pending. Invite and remove a colleague by real mail. | Switch teams off. Keep records. |
| Sign-in rehearsal. Supply mail and login accounts and keys. | `AUTH_MIGRATION_URL` `AUTH_DATABASE_URL` `AUTH_ORIGIN` `AUTH_SECRET` `AUTH_MAIL_URL` `AUTH_MAIL_SECRET` | Local flows. Install the separate sign-in tables. Time a private [move and return](SIGN_IN_MOVE.md) with real providers. | Discard the copy. |
| Sign-in move. Approve downtime and tell people to sign in again. | `AUTH_MOVE_URL` `AUTH_ISSUERS` `AUTH_SELF_HOSTED` `VITE_AUTH_SELF_HOSTED` `VITE_AUTH_SOCIAL` | Passwords do not move. Test old places, phone, email codes and recovery. | Close access. Run the rehearsed return. New passkeys and links are lost. |
| Privacy. Approve each processor and retention period. Start cleanup workers. | `DATA_EXPORT` `VITE_DATA_EXPORT` `RECORDING_VERSION` `VITE_RECORDING_VERSION` `PROVIDER_VERSION` `OPENAI_VERSION` `DRAW_PROVIDER_VERSION` | Local files. Download an archive, cancel one deletion and verify another after seven days. | Stop new requests. Keep cancellation and cleanup running. |
| Legal. Obtain [counsel’s approval](legal/README.md) and a monitored contact. | `LEGAL_APPROVAL` `LEGAL_VERSION` `LEGAL_REVIEW` `LEGAL_LIVE` `VITE_LEGAL_LIVE` `TERMS_VERSION` `PRIVACY_VERSION` | Drafts only. Publish pages first. Match versions and confirm one request to agree. | Restore approved pages and versions. |
| Test payments. Choose prices, taxes and refund terms. Supply Stripe test keys. | `BILLING` `VITE_BILLING` `BILLING_PLANS` `BILLING_RETURN_URL` `STRIPE_SECRET_KEY` `STRIPE_WEBHOOK_SECRET` | Simulated bills. [Check](BILLING.md) payment, late payment, cancellation and refund in Stripe test mode. | Disable test billing. |
| Live payments. Verify the merchant and payout accounts. Replace test keys and prices. | `BILLING_LIVE` `BILLING` `VITE_BILLING` | No live charges tested. Match an approved purchase and refund to their invoice. | Close checkout. Reconcile existing bills. |
| Company login, then directories. Supply a verified domain and provider keys. | `SSO` `AUTH_SSO` `VITE_SSO` `VITE_COMPANY_LOGINS` `SCIM` `AUTH_DIRECTORY` `VITE_SCIM` | Local provider. Test each Owner’s passkey and a real directory removal. | Relax mandatory login first. Disconnect the directory and provider. |
| Staff. Choose roles and independent service keys. | `API_SERVICE_KEYS` `STAFF_LOGIN` | Local roles. Check two-step login and that support cannot refund. | Close the console and revoke sessions. |
| Browser policy. Approve trusted sites. Report first, then enforce. | `CSP_ORIGINS` `CSP_REPORTS` `CSP_MODE` `DOCS_CSP` | Local pages only. Check live sign-in, scans, maps and payment reports. | Resume reporting and republish. |
| Database isolation. Approve separate roles. Install [row policies](ACCOUNT_OPERATIONS.md) first. | `TENANT_RLS` | Local database. Check unrelated teams, shares, workers and billing on the upgraded copy. | Switch off. Let requests finish before removal. |
