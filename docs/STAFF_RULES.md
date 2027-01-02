# Staff rules and their tests

[Section 6](ACCOUNTS.md#6-our-own-side) governs the console at `admin.html`.
Set `STAFF_LOGIN=true` for both the API and the web build. The API requires
`ORGANIZATIONS=true` and `AUTH_SELF_HOSTED=true`. Only the boolean switch is
public. The default is off. Rebuild the web client when changing it.

## Staff roles

Use the existing person's ID from `/api/v1/people/me` after they have set up
two-step login. In the API directory, run
`uv run python -m app.scripts.first_staff <person-uuid> --reason bootstrap`.
It records the first admin once. Subsequent changes go through Staff.

| Role     | Operations                                                                                                                          |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Support  | Sign in, find and inspect customers, open a place with support access, resend an invitation, read reports and scan requests         |
| Operator | Support operations, suspend and restore                                                                                             |
| Admin    | Operator operations, staff directory and roles, assign a missing Owner, request personal deletion, grant credit and request refunds |

The [allowlist](../apps/api/app/services/staff.py) applies to every staff route.
The [API tests](../apps/api/tests/test_staff.py) enumerate all 15 and check
each role and a nonstaff person. [Customer rules](ACCOUNTS_RULES.md) cover
the member, key and sharing gates. A staff visit is a read-only place preview.
A signed hosted session ID must still match its person and a two-step method
(app or backup code) on the server. Membership alone grants no staff role.

## Section 6

| Rule                                                                                                                                                             | Checks                            | Representative test                                                                                                                             |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Staff login defaults off. Enable the console only with organizations and hosted sign-in.                                                                         | S0–S3, W0–W1, W16                 | `test_off`, `test_prerequisites`, `preserves legacy settings while disabled`                                                                    |
| Staff are people with one role of support, operator or admin. Upgrade existing organizations additively.                                                         | S4–S7                             | `test_staff_upgrade`                                                                                                                            |
| The signed session proves two steps. Recheck the session, active person and role after waiting for another operation.                                            | S8–S20, S105                      | `test_proof`, `test_live_checks`, `test_session_bound`, `test_staff_lock`                                                                       |
| Deny unknown operations, methods and roles. Each role has only its listed permissions.                                                                           | S21–S27, W7                       | `test_unknown_route`, `test_staff_permissions`, `asks for a reason and only offers authorized operations`                                       |
| Bootstrap the first administrator once by command. Record it.                                                                                                    | S28–S32                           | `test_bootstrap`                                                                                                                                |
| No self-promotion or last-admin removal. Remove staff status before deleting the person.                                                                         | S33–S38                           | `test_role_race`, `test_last_admin`, `test_recovery_guards`                                                                                     |
| The shared write token stays with machines. Refuse browser use, founder linking and older operator access to customer places.                                    | S39–S43                           | `test_machine_boundary`                                                                                                                         |
| The browser removes saved operator credentials and their prompts. Staff requests omit cookies, refuse redirects and bypass the cache.                            | W2–W6, W9–W15                     | `removes the legacy credential before hydration and refuses new writes`, `hides token login even for a saved link`, `hides the settings prompt` |
| Find a customer. Show organization, people, plan, usage, builds, deletion state and active place IDs. Show counted originals and generated bytes separately.     | S49–S50, S63, S95–S103, S106–S117 | `test_customer`, `test_scope`, `test_storage_scope`, `test_generated_meter`                                                                     |
| Opening a place requires the customer's current grant for that exact place for every staff role. The customer sees each visit.                                   | S51, S64–S73                      | `test_visits`, `test_scope`                                                                                                                     |
| Suspend and restore. Suspended members have read-only access and links and place keys stop immediately.                                                          | S61–S62, S74–S76                  | `test_suspend`, `test_scope`                                                                                                                    |
| Resend only in the original organization with a qualified inviter. Keep the active invitation, enforce freshness and delivery limits.                            | S60, S82–S88                      | `test_invitation`, `test_resend_limits`                                                                                                         |
| Assign an Owner in recovery or request involuntary deletion from the personal home. Require a fresh login and end sessions at deletion.                          | S54–S55, S77–S81, S104, S118–S120 | `test_recovery`, `test_recovery_guards`, `test_live_checks`                                                                                     |
| Grant credit and request Stripe refunds through billing. Require an enabled adapter, positive minor units and a unique reference per operation and organization. | S56–S57, S89–S94                  | `test_adjustments`                                                                                                                              |
| Read reports and scan requests.                                                                                                                                  | S58–S59                           | `test_customer`                                                                                                                                 |
| Ask for a reason for every action and record the actor, action, reason and target in the same transaction.                                                       | S44–S62, W8                       | `test_staff_permissions`, `test_visits`, `test_suspend`, `test_role_race`, `test_customer`                                                      |

## Billing and verification

When available, billing supplies `usage.stored_bytes` and the organization's
`billing_state.generated_bytes`. An absent measurement displays as a dash.
With staff sign-in and billing configured, an Admin selects a paid invoice and
enters the amount in the displayed currency. The billing adapter rechecks the
customer and remaining amount and commits the request with its audit event.
The retention pass retries the same request after an interruption. A request
still pending after 23 hours shows “Not certain” while the provider lookup and balance checks run. See the
[billing rules](BILLING_RULES.md) and the provider tests with simulated invoices.

The [inventory](../apps/api/tests/staff_rules.jsonl) pairs every check with its
source change and exact test. From `apps/api`, run
`uv run python tests/check_staff_rules.py --list` to list them. Set `PIECE`
to a scratch directory and `TEST_DATABASE_URL` to a disposable migrated database.
Run `heavy uv run python tests/check_staff_rules.py` to exercise the changes
one at a time on copies. The [runner](../apps/api/tests/check_staff_rules.py)
uses the core checker and the [web tests](../apps/web/src/admin/staff.test.tsx).
Pass individual check IDs to run a subset.

With a dedicated `E2E_PORT`, run
`STAFF_LOGIN=true heavy pnpm --filter @twin/web exec playwright test -c e2e/staff.config.ts --trace off`
from the repository root. Repeat with `STAFF_LOGIN=false` for the original console.
The enabled run writes the picture index under `$PIECE/pictures`.

## Joined service checks

Run `tests/check_staff_rules.py` with these IDs from the API directory.

| ID   | Rule                                                                    | Test                                                                     |
| ---- | ----------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| S121 | Check the organization before exchanging a bridge code.                 | `staff::test_paused_devices[False]`                                      |
| S122 | Recheck the organization when a bridge renews.                          | `staff::test_paused_devices[True]`                                       |
| S123 | A recording can resume after the organization is restored.              | `staff::test_paused_devices[False]`                                      |
| S124 | Refuse devices belonging to deleted organizations.                      | `staff::test_paused_devices[True]`                                       |
| S125 | Allow credit during suspension.                                         | `staff::test_paused_recovery`                                            |
| S126 | Allow refund during suspension.                                         | `staff::test_paused_recovery`                                            |
| S127 | Allow assign during suspension.                                         | `staff::test_paused_recovery`                                            |
| S128 | Allow retire during suspension.                                         | `staff::test_paused_recovery`                                            |
| S129 | An unconfirmed support resend keeps the earlier link working.           | `staff::test_resend_delivery[True]`                                      |
| S130 | An unconfirmed team resend keeps the earlier link working.              | `staff::test_resend_delivery[False]`                                     |
| S131 | Remove staff network and browser fields from customer Activity and CSV. | `staff::test_staff_activity_privacy`                                     |
| S132 | Require three characters for a name search.                             | `staff::test_find_limits`                                                |
| S133 | Record the match count and keyed search digest.                         | `staff::test_find_limits`                                                |
| S134 | Keep service keys out of browser requests.                              | `staff::test_live_boundary`                                              |
| S135 | Require a separate live service key before starting staff login.        | `staff::test_live_boundary`                                              |
| W17  | Remove stored session manager keys.                                     | `retires the worlds session manager prompt and stored key in staff mode` |
| W18  | Prevent writing a manager key.                                          | `retires the worlds session manager prompt and stored key in staff mode` |
| W19  | Ask for sign-in on the change map.                                      | `retires the worlds session manager prompt and stored key in staff mode` |

| Rule                                                            | ID   | Test                           |
| --------------------------------------------------------------- | ---- | ------------------------------ |
| Use the verified hosted identity for administrative retirement. | S136 | `staff::test_retirement_queue` |
