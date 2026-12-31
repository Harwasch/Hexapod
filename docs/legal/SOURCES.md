# Evidence for the legal drafts

Each entry identifies a paragraph by page and HTML id. The number in parentheses
counts all its sentences. The references cover them in order, with common evidence
grouped. Directions and proposed legal obligations point to counsel questions or
approval fields. They are not assertions of a signed contract. Line numbers locate
the reviewed version. The test follows the named symbol when lines move.

## Reading the switches

All output requires LEGAL_LIVE=true and a complete approval. App means the places
site. Teams requires ORGANIZATIONS. Rights requires ORGANIZATIONS and DATA_EXPORT.
Agreement additionally requires LEGAL_LIVE in the API and current TERMS_VERSION and
PRIVACY_VERSION. Auth requires AUTH_SELF_HOSTED and its web mirror. Billing requires
ORGANIZATIONS, BILLING=test or live and configured Stripe for hosted payments.
Real subscriptions additionally require BILLING_LIVE=true. Archive requires
OPS_ARCHIVE and the separate bucket lifecycle. Settings name possible flows.
Confirm the enabled set and contracts at review.

The rights, auth, billing and ops prefixes select codex/feat-data-rights,
codex/feat-auth-service, codex/feat-billing and codex/feat-ops-security respectively.
Launch selects origin/claude/fix-launch-gaps. The checker uses local files after
integration. The inventory describes individual provider flows, including optional
ones. It does not establish provider contracts or deployment locations.

## Shared layout and security.txt

- `shared#header` Draft status, version and date · `apps/web/scripts/legal.mjs:25#const label` `docs/legal/release.json:2#version` `docs/legal/release.json:3#date`
- `shared#footer` Approval fields and navigation · `apps/web/scripts/legal.mjs:8#const titles` `docs/legal/release.json:5#COMPANY LEGAL NAME` `docs/legal/release.json:6#COMPANY ADDRESS` `docs/legal/release.json:7#CONTACT` `docs/legal/release.json:8#EFFECTIVE DATE`
- `security.txt#fields` Version, date, contact and expiry · `apps/web/scripts/legal.mjs:58#Contact: mailto` `apps/web/scripts/legal.mjs:59#Expires:` `docs/legal/release.json:24#SECURITY EMAIL` `docs/legal/release.json:25#SECURITY EXPIRY`

## privacy

- `privacy#operator (2)` Approval · `docs/legal/release.json:5#COMPANY LEGAL NAME` `docs/legal/release.json:13#PRIVACY CONTACT`
- `privacy#identity (2)` Teams and CUSTOMER_MIN_AGE set to 18 · `rights@docs/DATA_INVENTORY.md:34#memberships` `apps/api/app/config.py:230#customer_min_age`
- `privacy#capture (3)` App, recording risks and permission · `rights@docs/DATA_INVENTORY.md:46#scene_scans` `rights@docs/DATA_INVENTORY.md:47#scene_elements` `rights@docs/DATA_INVENTORY.md:55#capture_devices` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:4#bystanders`
- `privacy#forms (3)` Request and report forms · `rights@docs/DATA_INVENTORY.md:44#scan_requests` `rights@docs/DATA_INVENTORY.md:45#Place description`
- `privacy#records (3)` Rights and Teams · `rights@docs/DATA_INVENTORY.md:40#agent_permissions` `rights@docs/DATA_INVENTORY.md:38#audit_events` `apps/api/app/api/v1/organizations.py:622#def activity_csv` `apps/api/app/api/gate.py:707#/activity.csv`
- `privacy#sharing (5)` Teams, including forwarded links and copies · `apps/api/app/api/gate.py:718#_VIEW_POSTS` `apps/api/app/api/v1/organizations.py:466#def share_place` `apps/api/app/api/v1/organizations.py:529#def open_link` `apps/api/app/api/gate.py:768#def _link_caller` `apps/api/app/api/v1/organizations.py:517#def revoke_share` `rights@docs/DATA_INVENTORY.md:11#already downloaded`
- `privacy#support (2)` Customer authorization in the gate and Rights · `apps/api/app/api/gate.py:531#def _grant` `apps/api/app/api/gate.py:1033#support.visit` `rights@apps/api/app/api/v1/privacy.py:50#class Support(` `rights@apps/api/app/api/v1/privacy.py:178#def support` `rights@apps/api/app/api/v1/privacy.py:291#caller.role not in` `rights@apps/api/app/api/v1/privacy.py:315#support.revoked`
- `privacy#choices (4)` Rights with RECORDING_VERSION, PROVIDER_VERSION and OPENAI_VERSION · `rights@apps/api/app/api/gate.py:1010#Recording consent required` `rights@apps/api/app/services/consents.py:18#Anthropic` `rights@apps/api/app/services/consents.py:69#consent.withdrawn` `rights@apps/api/app/api/v1/privacy.py:160#consents.decide` `rights@apps/api/app/services/consents.py:204#def authorize_stage` `rights@apps/api/app/services/consents.py:212#def openai_allowed` `rights@apps/api/app/api/v1/privacy.py:233#consents.OPENAI`
- `privacy#modeling (3)` AGENT_CUSTOMERS hosted and customer routes · `apps/web/src/scene/agent/runs.ts:53#Anthropic keeps` `rights@docs/DATA_INVENTORY.md:100#Modeling agent instructions` `apps/web/src/scene/agent/runs.ts:54#your own account`
- `privacy#billing (2)` Billing and optional home deposit · `apps/home/functions/deposit.js:4#straight to Stripe` `billing@apps/api/app/services/stripe.py:179#checkout/sessions` `billing@apps/api/app/services/billing.py:99#invoices=` `billing@docs/BILLING.md:4#subscription`
- `privacy#recipients (2)` Navigation and approval · `apps/web/scripts/legal.mjs:8#const titles` `docs/legal/release.json:15#SALE SHARING AND TRAINING TERMS`
- `privacy#raw (4)` Rights with rawDays · `rights@docs/DATA_INVENTORY.md:15#Only an Owner` `rights@apps/api/app/api/v1/privacy.py:47#Literal[30, 90, 365]` `rights@apps/api/app/services/full_delete.py:681#def expire_raw` `rights@apps/api/app/services/full_delete.py:729#jobs.ACTIVE_STATUSES`
- `privacy#recovery (2)` Guest expiry and place retention · `rights@docs/DATA_INVENTORY.md:7#unclaimed guest` `apps/api/app/services/place_retention.py:23#RETENTION =` `apps/api/app/services/place_retention.py:47#def restorable`
- `privacy#export (3)` Rights, personal exports · `rights@apps/api/app/services/data_export.py:451#profile.json` `rights@apps/api/app/services/data_export.py:469#consents.json` `rights@apps/api/app/services/data_export.py:498#activity.json` `rights@apps/api/app/services/data_export.py:381#def evidence` `rights@apps/api/app/services/data_export.py:63#class Parts` `rights@apps/api/app/services/data_export.py:226#def download` `rights@apps/api/app/services/data_export.py:47#LIFETIME =` `rights@apps/api/app/services/data_export.py:696#utcnow() + LIFETIME`
- `privacy#cancel (5)` Rights and Teams · `rights@apps/api/app/api/v1/account.py:268#require_fresh_sign_in(caller)` `rights@apps/api/app/api/gate.py:613#/privacy/cancel` `rights@docs/DATA_INVENTORY.md:8#completed handover` `rights@apps/api/app/services/account_deletion.py:250#def plan_exit`
- `privacy#erasure (6)` Rights with managed sign-in, Auth during transition, configured mail · `rights@apps/api/app/services/account_deletion.py:423#def impact` `rights@apps/api/app/services/full_delete.py:891#def erase_home` `rights@apps/api/app/services/full_delete.py:1136#def erase_identity` `rights@apps/api/app/services/sign_in_erasure.py:75#neon_auth.session` `rights@apps/api/app/services/sign_in_erasure.py:42#self.revoke(` `rights@apps/api/app/services/sign_in_erasure.py:38#self.expired` `rights@apps/api/app/services/full_delete.py:956#ticket.first_failure` `rights@apps/api/app/services/full_delete.py:960#appleRevocationUnavailable` `auth@apps/auth/README.md:26#Identity tombstones` `rights@apps/api/app/services/account_deletion.py:457#event="requested"` `rights@apps/api/app/services/account_deletion.py:480#event="cancelled"` `rights@apps/api/app/services/full_delete.py:965#event="done"`
- `privacy#requests (3)` Rights and optional REQUEST_RETENTION_DAYS · `rights@apps/api/app/services/full_delete.py:554#def purge_requests` `rights@apps/api/app/services/full_delete.py:654#def erase_reports` `rights@docs/DATA_INVENTORY.md:44#REQUEST_RETENTION_DAYS` `rights@docs/DATA_INVENTORY.md:45#Place description`
- `privacy#remains (3)` Activity, receipts and local copies · `rights@docs/DATA_INVENTORY.md:38#audit_events` `rights@docs/DATA_INVENTORY.md:43#deletion_receipts` `rights@docs/DATA_INVENTORY.md:11#already downloaded` `rights@docs/DATA_INVENTORY.md:112#Browsers and phones`
- `privacy#rotation (4)` BACKUP_BUCKET or BACKUP_TO_STORAGE, estimate 14 + 7 × 3 + 1 · `apps/api/app/services/db_backup.py:63#KEEP_DAILY =` `apps/api/app/services/db_backup.py:64#KEEP_WEEKLY =` `apps/api/app/services/db_backup.py:131#def to_prune` `rights@apps/api/app/services/full_delete.py:76#BACKUPS_KEEP =` `rights@docs/DATA_INVENTORY.md:84#With gaps`
- `privacy#archive (3)` Archive, expiry targets and approval · `ops@docs/ACCOUNT_OPERATIONS.md:30#Each unique prefix` `ops@infra/ops/archive-lifecycle.json:7#Expiration` `ops@infra/ops/archive-lifecycle.json:8#NoncurrentDays` `docs/legal/release.json:16#RECORD RETENTION AND BACKUP LIMITS`
- `privacy#rights (2)` Counsel review · `docs/legal/release.json:13#PRIVACY CONTACT` `docs/legal/release.json:14#LEGAL BASES AND REGIONAL RIGHTS` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:5#EU and UK` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:6#California`

## terms

- `terms#contract (3)` Proposed parties and CUSTOMER_MIN_AGE · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:3#Who contracts` `apps/api/app/config.py:230#customer_min_age`
- `terms#account (3)` Directions and links · `apps/web/scripts/legal.mjs:8#const titles` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#enforcement`
- `terms#content (3)` Proposed licence · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#content licence`
- `terms#team (3)` Teams · `rights@docs/DATA_INVENTORY.md:8#Team places` `apps/api/app/api/v1/organizations.py:529#def open_link` `apps/api/app/api/v1/organizations.py:517#def revoke_share`
- `terms#reliance (2)` Proposed limits · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#warranties`
- `terms#payment (3)` Billing with an offer, automatic tax and portal cancellation configured · `billing@docs/BILLING.md:18#offer` `billing@apps/api/app/services/stripe.py:172#automatic_tax` `billing@docs/BILLING.md:27#cancellation enabled` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:13#recurring charges`
- `terms#overdue (3)` Billing and approval · `billing@docs/BILLING.md:54#seven days of grace` `billing@docs/BILLING.md:58#never schedules` `docs/legal/release.json:11#CANCELLATION AND REFUNDS`
- `terms#ending (4)` Rights and proposed enforcement · `rights@apps/api/app/api/v1/privacy.py:274#data_export.request` `rights@apps/api/app/api/v1/privacy.py:266#response = delete_me` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#enforcement` `docs/legal/release.json:12#NOTICE OF CHANGES`
- `terms#versions (1)` Agreement, pending versions only · `rights@apps/api/app/services/consents.py:38#def pending` `rights@apps/api/app/services/consents.py:32#Consent.version` `rights@apps/api/app/api/v1/privacy.py:154#expected = consents.pending`
- `terms#law (3)` Proposed limits · `docs/legal/release.json:10#LIABILITY CAP AND EXCEPTIONS` `docs/legal/release.json:9#GOVERNING LAW AND COURTS`
- `terms#notices (1)` Launch build licence list · `launch@apps/web/vite.config.ts:258#licences.txt`

## cookies

- `cookies#scope (2)` App only · `apps/web/src/sites.ts:28#app: [`
- `cookies#neon (2)` Managed sign-in proxy · `apps/web/src/__tests__/authProxy.test.ts:39#__Secure-neon-auth.session_token` `functions/neon-auth/[[path]].js:26#const COOKIE`
- `cookies#session (2)` Auth on HTTPS, Better Auth session cookies · `auth@apps/auth/options.mjs:131#cookiePrefix` `auth@apps/auth/options.mjs:132#useSecureCookies` `auth@apps/auth/test/guards.test.mjs:406#teloverse.session_token` `auth@apps/auth/service.mjs:426#dont_remember`
- `cookies#provider (2)` Auth with external sign-in, database state · `auth@apps/auth/provider.mjs:9#__Host-teloverse.provider` `auth@apps/auth/provider.mjs:16#nonce ? 300` `auth@apps/auth/options.mjs:131#cookiePrefix` `auth@apps/auth/package.json:12#better-auth`
- `cookies#challenge (2)` Auth with two-step and passkeys · `auth@apps/auth/service.mjs:106#two_factor` `auth@apps/auth/options.mjs:23#twoFactorCookieMaxAge` `auth@apps/auth/options.mjs:45#passkey({` `auth@apps/auth/package.json:13#@better-auth/passkey`
- `cookies#known (2)` Auth, known browser · `auth@apps/auth/browser.mjs:5#__Host-teloverse.known` `auth@apps/auth/browser.mjs:4#const DAYS` `auth@apps/auth/browser.mjs:51#export const keep`
- `cookies#guest (2)` App · `apps/web/src/scene/guest.ts:20#worldops.guest` `apps/web/src/capture/session.ts:53#worldops.camera.device`
- `cookies#settings (2)` App preferences and separate sign-in · `apps/web/src/state/settings.ts:172#twin.settings.v1` `apps/web/src/state/settings.ts:128#writeToken` `apps/web/src/scene/account.ts:154#account-separate`
- `cookies#timeline (1)` App · `apps/web/src/scene/timeline/look.ts:3#twin.timeline.v1`
- `cookies#pair (3)` App · `apps/web/src/scene/pairing.ts:22#scene-pairing:` `apps/web/src/capture/access.ts:14#worldops.camera.key:`
- `cookies#follow (2)` App · `apps/web/src/scene/follow.ts:3#scene-follow:` `apps/web/src/scene/trash.ts:20#scene-undo` `apps/web/src/scene/RoomView.tsx:210#UNDO_KEY,`
- `cookies#bridge (2)` App and phone embed · `apps/web/src/scene/account.ts:309#bridge-return` `apps/web/src/globe-embed/memory.ts:4#twin.embed.memoryReduced`
- `cookies#cache (1)` App Cache Storage · `apps/web/src/scene/cardCache.ts:4#place-cards.v1`
- `cookies#controls (4)` Local controls and approval · `apps/web/src/scene/guest.ts:24#guestOf` `apps/web/src/scene/account.ts:10#session cookie` `docs/legal/release.json:17#BROWSER STORAGE PERIODS AND CHOICES`

## subprocessors

- `subprocessors#scope (2)` Approval · `docs/legal/release.json:18#PROVIDERS REGIONS AND RETENTION`
- `subprocessors#cloud (3)` Hosted service · `rights@docs/DATA_INVENTORY.md:94#Cloudflare Pages` `rights@docs/DATA_INVENTORY.md:95#Fly.io` `rights@docs/DATA_INVENTORY.md:92#Neon and managed`
- `subprocessors#backups (2)` Archive · `ops@docs/ACCOUNT_OPERATIONS.md:27#private S3 bucket` `ops@apps/api/app/scripts/archive.py:71#def recordings` `apps/web/scripts/legal.mjs:8#const titles`
- `subprocessors#monitoring (2)` SENTRY_DSN, check URLs and software builds · `rights@docs/DATA_INVENTORY.md:105#Sentry and Healthchecks.io` `rights@docs/DATA_INVENTORY.md:109#GitHub`
- `subprocessors#identity (2)` Social providers, Auth with SSO or SCIM · `rights@docs/DATA_INVENTORY.md:93#Apple and Google` `auth@apps/auth/options.mjs:67#env.SSO` `auth@apps/auth/options.mjs:104#env.SCIM` `auth@apps/auth/options.mjs:108#directoryIdentity(`
- `subprocessors#mail (2)` SMTP or Auth with AUTH_MAIL_URL and password writes · `rights@docs/DATA_INVENTORY.md:104#Configured SMTP` `auth@apps/auth/README.md:43#AUTH_MAIL_URL` `auth@apps/auth/README.md:47#password range` `auth@apps/auth/options.mjs:33#haveIBeenPwned()`
- `subprocessors#payment (2)` Billing and optional deposits · `apps/home/functions/deposit.js:4#straight to Stripe` `billing@apps/api/app/services/stripe.py:172#automatic_tax` `billing@apps/api/app/services/stripe.py:173#customer_update`
- `subprocessors#live (2)` LIVEKIT_URL and selected compute hosts · `rights@docs/DATA_INVENTORY.md:97#LiveKit` `rights@docs/DATA_INVENTORY.md:96#RunPod`
- `subprocessors#ai (4)` AGENT_CUSTOMERS hosted route with Rights and OPENAI_VERSION for finishing · `apps/web/src/scene/agent/runs.ts:53#Anthropic keeps` `rights@docs/DATA_INVENTORY.md:100#Modeling agent instructions` `rights@docs/DATA_INVENTORY.md:101#Optional hosted modeling finish` `rights@apps/api/app/services/consents.py:212#def openai_allowed` `rights@apps/api/app/api/v1/privacy.py:233#consents.OPENAI`
- `subprocessors#other (2)` Optional LIVE_ALERTS and research, Rights for Anthropic consent · `rights@docs/DATA_INVENTORY.md:100#Optional alert stills` `rights@docs/DATA_INVENTORY.md:100#land selection` `rights@apps/api/app/services/consents.py:169#phone_question`
- `subprocessors#draw (2)` DRAW_VIEW with DRAW_MODELS, Rights with DRAW_PROVIDER_VERSION for Atlas · `rights@docs/DATA_INVENTORY.md:98#World Labs (Atlas)` `rights@docs/DATA_INVENTORY.md:99#Modal (WorldVerse)` `rights@apps/api/app/services/consents.py:20#DRAW_PROVIDER`
- `subprocessors#assets (2)` Configured Worlds providers and asset hosts · `rights@docs/DATA_INVENTORY.md:102#Configured Worlds model services` `rights@docs/DATA_INVENTORY.md:103#Poly Haven`
- `subprocessors#maps (1)` Optional map services · `rights@docs/DATA_INVENTORY.md:106#Cesium ion`
- `subprocessors#imagery (1)` Optional spatial analysis · `rights@docs/DATA_INVENTORY.md:107#Element 84`
- `subprocessors#reference (1)` Optional public data · `rights@docs/DATA_INVENTORY.md:108#USGS`
- `subprocessors#change (2)` Approval · `docs/legal/release.json:20#SUBPROCESSOR NOTICE AND OBJECTIONS` `docs/legal/release.json:13#PRIVACY CONTACT`

## dpa

- `dpa#parties (2)` Proposed scope and precedence · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:3#Who contracts`
- `dpa#scope (2)` Proposed responsibilities · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:4#What permission`
- `dpa#subjects (2)` Proposed data schedule · `rights@docs/DATA_INVENTORY.md:34#memberships` `rights@docs/DATA_INVENTORY.md:46#scene_scans` `rights@docs/DATA_INVENTORY.md:47#scene_elements` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:4#bystanders`
- `dpa#purpose (2)` Proposed instructions · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:5#processing grounds`
- `dpa#confidentiality (4)` Proposed safeguards, Teams and customer authorization · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:11#confidentiality` `apps/api/app/api/gate.py:531#def _grant` `apps/api/app/api/gate.py:1033#support.visit`
- `dpa#vendors (3)` Proposed authorization and obligations · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:7#Which providers` `docs/legal/release.json:20#SUBPROCESSOR NOTICE AND OBJECTIONS`
- `dpa#transfers (1)` Approval · `docs/legal/release.json:19#TRANSFER SAFEGUARDS`
- `dpa#assistance (3)` Proposed rights and incident assistance · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:11#assistance` `docs/legal/release.json:21#INCIDENT NOTICE`
- `dpa#audit (1)` Proposed review process · `docs/legal/release.json:22#AUDIT TERMS`
- `dpa#end (3)` Proposed return, deletion and recovery procedure under Archive · `docs/legal/release.json:23#RETURN AND DELETION DEADLINE` `ops@docs/ACCOUNT_OPERATIONS.md:31#Reapply erasures` `ops@docs/ACCOUNT_OPERATIONS.md:50#OPS_RESTORE_ERASURES`

## acceptable-use

- `acceptable-use#scope (1)` Proposed permitted use · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#content licence`
- `acceptable-use#permission (3)` Proposed recording rules · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:4#bystanders`
- `acceptable-use#review (3)` Teams link handling and directions · `apps/api/app/api/v1/organizations.py:529#def open_link` `apps/api/app/api/v1/organizations.py:517#def revoke_share`
- `acceptable-use#harm (2)` Proposed privacy rules · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:4#bystanders`
- `acceptable-use#limits (2)` Proposed access rules · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:12#enforcement`
- `acceptable-use#report (3)` App report and directions · `apps/web/report.html:14#form id="report"` `apps/web/scripts/legal.mjs:8#const titles` `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:11#security reporting`

## security

- `security#contact (2)` Approval · `docs/legal/release.json:24#SECURITY EMAIL` `docs/legal/release.json:26#DISCLOSURE POLICY`
- `security#instructions (3)` Proposed reporting steps · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:11#security reporting`
- `security#stop (3)` Proposed boundaries · `docs/legal/QUESTIONS_FOR_THE_LAWYER.md:11#security reporting`
- `security#authentication (2)` Auth · `auth@apps/auth/options.mjs:45#passkey({` `auth@apps/auth/options.mjs:20#twoFactor({` `auth@docs/SIGN_IN_MOVE.md:12#backup codes`
- `security#roles (4)` Teams · `apps/api/app/api/gate.py:682#RANK =` `apps/api/app/api/gate.py:718#_VIEW_POSTS` `apps/api/app/api/gate.py:694#/memberships` `apps/api/app/api/gate.py:707#/activity.csv` `apps/api/app/api/v1/organizations.py:466#def share_place`
- `security#links (2)` Teams · `apps/api/app/api/v1/organizations.py:529#def open_link` `apps/api/app/api/v1/organizations.py:517#def revoke_share` `apps/api/app/api/gate.py:783#linksAllowed`
- `security#visits (2)` Rights with customer authorization · `apps/api/app/api/gate.py:531#def _grant` `rights@apps/api/app/api/v1/privacy.py:178#def support` `rights@apps/api/app/api/v1/privacy.py:53#Literal[24, 72]` `rights@apps/api/app/api/v1/privacy.py:315#support.revoked`
- `security#copies (2)` App recovery and backup guidance · `apps/api/app/services/place_retention.py:23#RETENTION =` `apps/api/app/services/db_backup.py:131#def to_prune` `ops@docs/ACCOUNT_OPERATIONS.md:31#14 days`

## External checks

- Compare modeling consent with [Anthropic’s commercial retention policy](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data) and confirm the applicable agreement and model before approval.
- Check [RFC 9116](https://www.rfc-editor.org/rfc/rfc9116.html) sections 2–4 for Contact, Expires and serving the text file.
- For Auth, review the pinned Better Auth packages at each upgrade. Version 1.7.32 uses
  `dist/state.mjs:75` for the database-backed state cookie and
  `@better-auth/passkey/dist/index.mjs:886` for the default challenge name.
  The password range request is in `dist/plugins/haveibeenpwned/index.mjs`.
  Confirm the managed cookie set and provider storage periods separately.
