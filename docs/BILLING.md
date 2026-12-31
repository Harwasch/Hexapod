# Teloverse billing

`BILLING=off` is the default. It installs no billing endpoints and uses the existing account
plan and daily budgets. Test and live billing store separate customer bindings and subscription
state on the organization. Migration `0080_billing` leaves the existing plan intact. Blank
Stripe settings count as unset. Billing off ignores both server secrets.

## Configuration

Enable `ORGANIZATIONS` first. Set `BILLING=test` for test mode. `BILLING=live` also requires
`BILLING_LIVE=true`. Supply the server-only `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
and an application HTTPS `BILLING_RETURN_URL` together for hosted payments. With no Stripe
configuration, purchase orders and the local usage summary are still available.

`BILLING_PLANS` is a JSON object keyed by plan ID. It defaults to an empty object. Each entry
may specify `seats`, `storageBytes`, `places`, `dailyScans`, `dailyBuilds`, `ownedTeams`, `sso`
and `activityLog`. Omit a limit to inherit the existing budget. SSO also requires the service
switch. Only entries with an `offer` are sold through Checkout. An offer supplies `name`,
`price` (display text including currency and interval), `priceId` (a unique recurring Stripe
price in the selected mode) and optionally `trialDays`. Verify the display text against each
configured price. Keep prices mapped while their subscriptions exist. A missing mapping
retains the last plan ID and records `unmapped` for staff in the active mode. Status and
dates continue to update. A limit missing from configuration inherits the existing budget.

Configure the Stripe endpoint at `POST /api/v1/billing/webhook` for snapshot events with API
version `2025-03-31.basil`. Subscribe to subscription, invoice and Checkout Session changes.
Configure Stripe Tax and a default Customer Portal with cancellation enabled at period end
and subscription changes disabled. Checkout requests automatic tax and address updates.
A repeated choice reuses the same pending session. Changing plans expires it first.
Trial eligibility ends with the first subscription in that billing mode.

## Operation

Owners and Admins access `GET /api/v1/billing` and `POST /api/v1/billing/open`. A base account
is Active. The summary samples usage at most once a minute. Daily quotas use a rolling 24 hours.
One person's rolling build allowance is the higher of their home and selected organization
limits. Each organization also has its own budget. Seats count accepted members. Admission
uses fresh counts under the organization lock. Warnings begin at 80%.

Storage counts original capture files, live segments and scan-request videos. Incomplete
file and video reservations expire after 24 hours of inactivity, on failure or when the video
link expires. A late completion must fit under the current limit. A rejected retry leaves the
recording on the phone. The retention pass clears abandoned uploads. It separately measures
outputs under the place, scene and job prefixes, plus inline previews. Staff can read
`billing_state.generated_bytes` on the organization. Customer meters omit it.

Each verified event refreshes the customer's current subscription and up to 100 recent invoices.
A billing advisory lock orders provider calls per organization. After the call, the API locks
the organization and checks the binding again. The activity receipt identifies the event
without storing its contents. Redelivery uses a fresh Stripe signature on the raw body.
A failed refresh rolls back the receipt. A delivery timestamp can be at most five minutes
away from server time in either direction.

The first observation of a past-due subscription starts seven days of grace. Uninterrupted
nonpayment then makes the organization read-only. Payment resets the clock for the next
lapse. A trial gets three hours for a delayed update. Ended terms and expired trials use the
default plan. Existing resources remain available to read, export and delete. New scans and
builds must fit the free limits. Billing never schedules data deletion.

From `apps/api`, `uv run python -m app.scripts.reconcile_billing` compares local state to the
provider and lists differing organization IDs. Exit codes are 0 for agreement, 1 for differences
and 2 for configuration or provider failure. The command checks the remaining organizations
after a failed comparison. Add `--event` with a Stripe event ID to select its customer from
a receipt or recover the event from the provider. Add `--apply` to refresh and audit differences.
Replay always uses current provider state. Multiple concurrent subscriptions or incomplete
subscription lists require operator review.

The staff console authorizes staff before calling `services.entitlements.purchase_order` in
its transaction. Pass a configured plan or `None` to end a purchase order. Checkouts must
be settled first. An existing provider subscription takes precedence.

## Deletion and restoration

Deletion queues cancellation at period end. Team Owners can still open the portal during
recovery. Restoring a team reverses the stop requested by deletion and preserves any
earlier customer cancellation. Call `services.billing.after_deletion` after committing an
account deletion or restoration. The retention worker retries pending changes and logs
failed stops and restorations. Keep the matching provider configuration available until
final erasure. When billing is disabled, outstanding live customers remain pending.

The retention pass calls `services.entitlements.erase` in a separate transaction per
organization. Other deletions continue if a provider call fails. The worker drains private
storage work from committed deletion receipts and retries incomplete cleanup on later passes.
Keep the retention pass enabled. Verify there is no pending storage work before downgrading
the schema.
