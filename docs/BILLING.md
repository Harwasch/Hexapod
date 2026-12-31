# Teloverse billing

`BILLING=off` is the default. It installs no billing endpoints and uses the existing account
plan and daily budgets. Test and live billing store separate customer bindings and subscription
state on the organization. Migration `0080_billing` leaves the existing plan intact.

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
configured price. Keep prices mapped while their subscriptions exist.

Configure the Stripe endpoint at `POST /api/v1/billing/webhook` for snapshot events with API
version `2025-03-31.basil`. Subscribe to subscription, invoice and Checkout Session changes.
Configure Stripe Tax and a default Customer Portal with cancellation enabled at period end
and subscription changes disabled. Checkout requests automatic tax and address updates.

## Operation

Owners and Admins access `GET /api/v1/billing` and `POST /api/v1/billing/open`. A base account
is Active. The summary samples usage at most once a minute. Daily quotas use a rolling 24 hours.
Storage counts original capture files, live segments and scan-request videos, including
multipart reservations. Generated build outputs are outside this meter. Seats count accepted
members. Admission uses fresh counts under the organization lock. Warnings begin at 80%.

Each verified event refreshes the customer's current subscription and up to 100 recent invoices
under that same lock. The activity receipt identifies the event without storing its contents.
Redelivery uses a fresh Stripe signature. A failed refresh rolls back the receipt. Past due
starts with the unpaid invoice and gives seven days of grace. An expired trial, ended plan
or elapsed grace period makes the organization read-only. Billing never schedules data deletion.

From `apps/api`, `uv run python -m app.scripts.reconcile_billing` compares local state to the
provider and lists differing organization IDs. Exit codes are 0 for agreement, 1 for differences
and 2 for configuration or provider failure. Add `--event` with a Stripe event ID to select the
customer from a receipt. Add `--apply` to refresh and audit differences. Replay always uses
current provider state. Multiple concurrent subscriptions or incomplete subscription lists
require operator review.

The staff console authorizes staff before calling `services.entitlements.purchase_order` in
its transaction. Pass a configured plan or `None` to end a purchase order. The final account
purge calls `services.entitlements.erase`. Keep the matching provider configuration available
through final erasure. A customer deletion retires its subscriptions. Ordinary cancellation
through the portal leaves organization data in place.
