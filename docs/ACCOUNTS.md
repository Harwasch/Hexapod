# Accounts, teams, privacy, billing: build contract

Goal: everything a business needs to sign up, manage its people and data, pay, and trust us,
on the web and the iPhone, plus what our own staff need to run it. Each piece below ships
behind its own switch, off by default, and is released separately.

## 1. People, organizations, places

- **`accounts` becomes the organization (the tenant).** Every existing `owner_id` stays
  correct and unchanged. Do not add a second tenant column to places, uploads or sites.
- New `people`: id, principal_id (unique), email, name, photo key, age fields, created,
  deleted. New `memberships`: person, account, role, joined. Backfill: every account with a
  principal gets one person who is its Owner. A new sign-in makes a person and an
  organization of one, in the same transaction.
- `accounts` gains name, kind (`personal`, `team`), suspended fields, settings, plan.
- The website names the selected team with `X-Organization` on each request. The choice
  belongs to one person in one tab. A request without a selection uses the person's home
  for lists and new places. For an existing object the API checks the caller's role in
  its organization. A mismatched selection or missing membership returns 404, subject
  to the separate single-place grants below. A place link can open through a direct
  membership or email grant while the list stays on the selected team.
- The home is `homeOrganizationId`, the person's legacy account or the founder account
  for a founder with no separate binding. When a shared home becomes a team the departing
  principal receives a new personal home. The team's places stay together.
- Roles, checked in `gate.py` once for every route, deny by default, as a table a test walks:

  | Can                                            | Owner | Admin | Editor | Viewer |
  | ---------------------------------------------- | ----- | ----- | ------ | ------ |
  | Open places                                    | yes   | yes   | yes    | yes    |
  | Scan, build, edit, restore, delete places      | yes   | yes   | yes    | no     |
  | Share places, place keys                       | yes   | yes   | yes    | no     |
  | People, invites, support access, activity      | yes   | yes   | no     | no     |
  | Billing                                        | yes   | yes   | no     | no     |
  | Company login, retention, transfer, delete org | yes   | no    | no     | no     |

- An Admin cannot change ownership. The last Owner of an active shared organization
  must arrange succession or explicitly delete the team. If membership ends without
  that choice, including while Teams is disabled, the organization keeps its data and
  is marked for Owner recovery. The purge worker checks membership before erasure.
- Invites: by email, role, hashed single-use token, 7 days, resend, revoke. Accepting needs a
  sign-in whose **verified** address matches. Never reveal whether an address has an account.
- Sharing one place: with a person by email (Viewer or Editor), or a view-only link (random
  256-bit token, hashed, expiry, off switch, and an organization setting that forbids links).
  A shared person reaches that place only, never lists, people or settings.
- The older `workspaces` tables belong to the land tools and stay as they are.
- Founder, guest, phone key, paired browser, place key and service callers behave as today.
  Existing gate tests must pass unedited except where a test asserts the old one-person model.

## 2. Sign-in service

With Teams alone the website can confirm a recent sign-in in place. The API verifies a
one-use code for the bearer’s verified email and checks that the sign-in returns the
same subject. It ends the extra session and issues a single-use five-minute proof for the chosen
account action. The website keeps this proof in memory. See [the API](ACCOUNTS_API.md).

Neon's hosted auth can't do two-step login, passkeys, SAML or SCIM, so we run Better Auth
ourselves. Our own tables, schema `auth`, same database, its own database role.

- Email code, password (breached-password check), Google, Apple, two-step login (app codes and
  backup codes), passkeys, session list and revoke, change email (confirm at both addresses),
  change password (ends other sessions), delete user, SSO (OIDC and SAML), SCIM.
- Same contract to the API: a 15-minute JWT, JWKS, `iss`, `aud`, `sub`, `email`,
  `emailVerified`. The API accepts a configured **list** of issuers during the move, so phone
  builds already installed keep working against the old one.
- The move keeps user ids and maps old principals to the same person. It is a script with a dry
  run and a check, and needs no password reset for people who use a code or Google.
- Served on the site's own address, as `functions/neon-auth` does now. Prove first whether it
  runs whole (SAML included) as a Cloudflare Function; if not, a small Node service on Fly.
- Fresh sign-in (5 min) for: delete, change email or password, turn off two-step login, transfer.
- An organization can require two-step login, or company login for its verified domains. An Owner
  keeps one way in that doesn't depend on the company's provider.
- SCIM removal ends the person's sessions and membership at once; the places stay.
- Rate limits per address and per IP. Email goes through one small sender interface: a console
  sender in development, a real one by configuration. Never log codes or tokens.

## 3. Data rights

- **Delete account**: say what goes and when before asking; needs a fresh sign-in. For 7 days
  the person can sign in only to cancel it. Then everything goes: rows, files, and the sign-in
  record with its sessions, linked logins and Apple token (revoked at Apple). Email when asked
  for, when cancelled and when done. The receipt counts sign-in rows, uploads and sites as well
  as places. A person who leaves an organization doesn't delete the organization's places; the
  only Owner of a team must transfer or delete it first.
- **Download my data**: a job makes a zip (profile, consents, activity as JSON; places, photos,
  recordings, models as files) with a manifest and checksums; the link works for 7 days, only for
  the person who asked. Large accounts are split into parts. Never built in memory.
- **Consent**: `consents` (person or guest, document, version, surface, time, withdrawn). Terms and
  Privacy are versioned; a new version asks once more. Scanning needs the recording consent, web
  and phone, stored on the server. AI processing by an outside company is its own choice, named,
  and off means those features don't run, not that they fail.
- **Retention**: per organization, raw recordings kept 30, 90, 365 days or until deleted (default
  until deleted; nothing existing is erased by turning this on).
- **Reports and scan requests**: staff can find, export and delete them by email.
- **Support access**: owner turns it on for a place or all, 24 or 72 hours, and sees each visit.
- `docs/DATA_INVENTORY.md`: every table, bucket prefix and outside company, what it holds, why, how
  long, how it is erased. A test fails when a new table or prefix isn't listed.

## 4. Activity log

`audit_events`: organization, actor (person, key, staff, system), action, target, IP, user agent,
time, small JSON detail without content or secrets. Append only: the app's database role can't
update or delete it, except the retention job. Every change to people, roles, invites, shares,
keys, sign-in settings, billing, support access, export, deletion, and every staff action writes
one in the same transaction. Owners and Admins can filter it and export CSV.

## 5. Plans and billing

- Entitlements in one place (`services/entitlements.py`): seats, storage, builds, scans, places,
  SSO, activity log. Today's daily caps move there unchanged and stay the default for everyone.
- Stripe Checkout and Customer Portal, tax by Stripe, webhooks verified, idempotent and replayable;
  the database is what the app reads. Trial, past due (7 days' grace, then read-only, never
  deleted), cancel at period end, invoices, purchase-order plans set by staff.
- No price is invented: plans come from configuration and the page shows none until they are set.
- Live keys are refused unless `BILLING_LIVE=true`.
- Usage: storage, builds and scans against the plan, and a warning at 80%.

## 6. Our own side

- Staff sign in as people with two-step login: `staff` (person, role `support`, `operator`,
  `admin`). The console stops accepting the shared write token once `STAFF_LOGIN=true`; the token
  remains for machines and moves out of the browser.
- Console: find a customer; organization, people, plan, usage, builds, deletion state; suspend and
  restore; resend an invite; grant credit; refund through Stripe; reports and requests queue. Opening
  a customer's place always needs their support access. Every action asks for a reason and is logged.
- A suspended organization is read-only for its members and its links stop.

## 7. Screens (web and iPhone)

Follow `docs/design/app-redesign/prototype` on `codex/research-app-redesign`: near-black, white main
button, teal only for live, red only for recording, Instrument Sans, 44 px targets. **Minimal text:**
no subtitles, captions or explainers. Web settings are their own code in `apps/web/src/account/`,
opened from the avatar, so they fit today's app and the new design alike.

Account, Security, Team, Privacy, Plan, Activity (roles hide what a person can't use), plus: accept
invite, share a place, cancel a deletion, choose organization, two-step at sign-in, new terms.
"Use token" leaves the customer sign-in screen (it moves to the staff console). The name is
Teloverse everywhere a customer looks. iPhone: Account, Security, Team (view and invite), Privacy;
plan is shown without a purchase button. `PrivacyInfo.xcprivacy` declares what the code really uses.

Every screen: keyboard and screen reader, 360 px to desktop, loading, empty, error and offline.

## 8. Legal pages

Drafts from what the code does: Privacy, Terms, Cookies, Subprocessors, Data Processing Addendum,
Acceptable Use, Security page and `/.well-known/security.txt`. They carry a version and stay marked as
drafts, not linked as in force, until Harrison's lawyer has approved them.

## 9. Operations

- Content-Security-Policy on every page (report-only first, then enforced).
- Postgres row-level security on tenant tables as a second lock behind the gate, tested by asking
  with the wrong organization set.
- Alerts for: erase overdue, backup overdue, webhook failures, sign-in failures rising, API down.
- Capacity: the database's monthly compute, storage and transfer against its plan, checked daily, with
  an alert at 70% and 90%. A used-up allowance must never be how we find out. The app shows a clear
  "temporarily unavailable" page and keeps phone recordings safe while the database can't be reached.
- Backups written with a key that can't delete; a second copy of raw recordings.
- Dependabot security updates, incident and breach runbook, access review checklist, SOC 2 control
  list mapped to what exists.

## Switches

`ORGANIZATIONS`, `AUTH_SELF_HOSTED`, `DATA_EXPORT`, `BILLING` (`off`, `test`, `live`), `STAFF_LOGIN`,
`SSO`, `SCIM`, `LEGAL_LIVE`. Off means today's behaviour exactly.

## Done means

- Each rule above has a test that fails without it. For the gate: every route in the API, times every
  role, times own, other and shared places, with the number of routes walked asserted.
- Attack tests: another organization's ids, a removed member's live JWT, a replayed invite, a reused or
  expired link, role escalation, the last owner, an unverified address, a suspended organization, a
  replayed webhook, SAML signature wrapping, open redirects, concurrent accept and remove.
- Migrations: forward on a copy with real-shaped rows, additive only, and the previous release still
  runs on the new schema.
- The gates in `AGENTS.md`, run on the development machine.
- Never in this public repo: real ids, addresses, keys, or a description of a hole that is still open.
