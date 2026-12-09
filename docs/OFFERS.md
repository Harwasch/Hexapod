# 2027 offer pages

The marketing site's quiet footer link opens `/offers`. The two live offer links are
`/offers/restoration` and `/offers/zone-0`. Each is a real HTML entry, generated from
`apps/web/src/offers/page.ts` during Vite's HTML transform. Cloudflare Pages serves
the directory index documents directly; no catch-all redirect or workflow is added.
Trailing slashes work too. The offer pages import no Cesium, Spark, React or third-party
analytics. Content and prices are readable without JavaScript; reservations require it.

`apps/web/src/brand.ts` contains the name, wordmark and offer colour/type tokens. Its
name also supplies the existing landing page. `apps/web/src/offers/config.ts` contains
all test prices. Change `offerPrices.version` when changing prices: every visit and
reservation records the version the visitor saw.

## Design

- **World:** a dry California hillside in late summer, flagged with pink survey ribbon. The colour tokens and the
  name are in `apps/web/src/brand.ts`. The one typeface is Bricolage Grotesque (OFL), subset to Latin with its
  weight and width axes and self-hosted at `public/fonts/`.
- **Copy rule:** one short headline per screen. Everything else is a drawing, a number, a label, a button or a form
  field. Sentences appear only inside the collapsed FAQ. Run a text audit before adding words.
- **Hero scenes** (`src/offers/scenes.ts`): drawn SVG on one shared clock of 5 s. Each moving part is a CSS animation
  placed by its delay, so `main.ts` can pause, replay or scrub everything together. Dragging across the scene, or
  using the arrow keys, compares before and after. Reduced motion starts on the finished frame, and that frame
  also renders without JavaScript.
- **Phones:** a docked "Reserve a 2027 slot" button sits above the safe area and steps aside when the form is on
  screen or a field has focus. Inputs are at least 16 px, and tap targets at least 44 px.
- **Design sources:** the skills digest at `~/Documents/hex-business/design-skills/DIGEST.md`.

## Attribution and storage

Send a link such as `/offers/restoration?ref=eci-josh`. Ref codes accept 1–80 ASCII
letters, numbers, hyphens or underscores. They are opaque campaign labels, not email
addresses. Invalid or missing codes become null. Offer-to-offer links preserve the code;
there are no cookies, fingerprints or third-party trackers. Views count document loads,
not unique people, and are best effort when the visitor's browser or network blocks them.

The existing FastAPI/Postgres connection (`DATABASE_URL`, Neon in production) stores:

- `offer_views`: UUID, server timestamp, offer slug (`offers` for the index), ref and
  price version.
- `offer_reservations`: the same attribution plus the viewed document's UUID, name,
  email, organisation, role, site location, acres or home city, timing and notes.

Migration `0041` creates both tables. It has **not** been applied to production. A lost
view does not prevent reserving. Each send has a UUID; retrying with that same UUID is
idempotent. No IP addresses, full referring URLs or payment details are stored in these
tables. Views are counts, not independently verified human visits. Records currently
have no automatic retention/deletion schedule; an operator can remove an enquiry on
request. A retention policy remains an operator decision before public outreach.

Public routes are `POST /api/v1/offers/views` and
`POST /api/v1/offers/reservations`. Input is bounded and validated; honeypot submissions
are acknowledged and discarded. The form allows a burst of three submissions and then
one per minute per client; views have a separate burst of 20 and refill of 30 per minute.
The existing trusted-proxy IP logic and in-process buckets apply before body parsing,
with a 24 KiB declared body cap. These limits are per API process, as with scan requests.
No write token is sent from the public forms.

## Export

`GET /api/v1/offers/export?ref=eci-josh&limit=500&offset=0` requires the existing
`API_WRITE_TOKEN`. It fails closed if no token is configured and sends `Cache-Control:
private, no-store`. The response includes `reservations`, `views`, `reservationTotal`,
`viewTotal`, `offset` and `limit`. Omit `ref` to see every campaign, including unattributed
rows. Increase `offset` by `limit` until it reaches both totals; both lists are oldest first.
Group by `ref`, `offerSlug` and `priceVersion` to compare interest at each test price.

Exact command, with `API_BASE_URL` and `API_WRITE_TOKEN` already set in the operator's shell:

```bash
curl --fail --silent --show-error --get \
  --header "Authorization: Bearer $API_WRITE_TOKEN" \
  --data-urlencode 'ref=eci-josh' --data 'limit=500' --data 'offset=0' \
  "$API_BASE_URL/api/v1/offers/export" > offers-eci-josh.json
```

The export contains contact details. It is intended for the operator, not the public
preview. No email notifications are sent; use the export to follow up.

## Preview and screenshots

The offline writer uses the same page renderer, SVGs, prices and CSS. It writes three
self-contained files with local navigation, inline styles and animation controls.
The form stays disabled and says “Preview only”; there are no API calls or external assets.

```bash
node apps/web/scripts/preview-offers.mjs /home/harrison/Documents/hex-business/offers/preview
```

For screenshots, start this worktree's server on its own port:

```bash
pnpm --filter @twin/web exec vite --host 127.0.0.1 --port 5198 --strictPort
```

In another terminal:

```bash
node apps/web/scripts/capture-offers.mjs http://127.0.0.1:5198 /home/harrison/Documents/hex-business/offers
```

This produces `offers-390.png`, `offers-1440.png`, `restoration-390.png`,
`restoration-1440.png`, `zone-0-390.png` and `zone-0-1440.png`. All offer API calls are
intercepted during capture, so screenshots cannot create production views or reservations.

## Local checks

```bash
pnpm format:check && pnpm lint && pnpm typecheck && pnpm test
E2E_PORT=5198 pnpm e2e --project=chromium --workers=2
pnpm build && node apps/web/scripts/check-bundle.mjs
pnpm contracts:check
cd apps/api
uv run ruff check . && uv run ruff format --check . && uv run mypy .
uv run pytest -q tests/test_offers.py
uv run pytest -q --without-db
```

Run heavy commands through `heavy` and use a disk-backed `TMPDIR`. The offer API tests
use an isolated SQLite file to exercise persistence without PostGIS, including a rehearsal
of migration 0041. The existing Postgres integration suite still needs `TEST_DATABASE_URL`
and the normal Alembic migration chain. SQLite coverage does not prove that chain on Postgres.

The Zone 0 FAQ links to the
[California Board of Forestry's official guidance](https://bof.fire.ca.gov/projects-and-programs/defensible-space-zones-0-1-and-2).
Copy deliberately gives no effective-date claim, regulatory approval or insurance promise.
Before outreach, confirm the final brand, test prices, field capacity, service scope and
privacy retention policy. A reservation records interest; it does not confirm a service slot.
