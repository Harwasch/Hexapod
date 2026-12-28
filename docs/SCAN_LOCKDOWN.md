# Scan lockdown: turning it on, checking it, turning it off

Every scan, place, file, job and site has an owner. Rows made before customer sign-in belong to the
founder. `apps/api/app/api/gate.py` decides who reaches what, before any route runs.

## The switch

`SCAN_LOCKDOWN` in `fly.toml`, applied by a deploy. A customer's rows are closed to everyone else in
all three.

| Setting  | Signed-out visitor                                                       | iPhone builds up to 71                                                     | Browser with a saved key, or signed in |
| -------- | ------------------------------------------------------------------------ | -------------------------------------------------------------------------- | -------------------------------------- |
| `off`    | Reads the founder's scans, as before                                     | Everything                                                                 | Everything it owns                     |
| `compat` | Reads one founder scan only with its exact random id. Every list is shut | Scan, stop, build, history and results work. The globe's site list is shut | Everything it owns                     |
| `full`   | Nothing                                                                  | Scan, stop, build and history work. **Cloud results don't open**           | Everything it owns                     |

- Unset means `full`, so a forgotten setting is closed, not open.
- Production runs `full` since 2026-12-28. Every phone build after 71 sends its key on every read.
- Don't go back to `compat`: someone who holds an exact id can open that upload's record in it, and
  real ids are in this public repository's history.

## Settings

| Setting                                            | Where                                  | Needed | What it does                                                                             |
| -------------------------------------------------- | -------------------------------------- | ------ | ---------------------------------------------------------------------------------------- |
| `SCAN_LOCKDOWN`                                    | `fly.toml`                             | yes    | The switch above                                                                         |
| `BROWSER_CAMERA`                                   | `fly.toml`                             | no     | Scanning from a web browser: `off`, `owner` (founder's places only, marked Test) or `on` |
| `CUSTOMER_AUTH_BASE_URL`                           | `fly.toml`                             | yes    | Neon Auth. `deploy.yml` builds the web app with it too                                   |
| `API_WRITE_TOKEN`                                  | Fly secret, already set                | yes    | The founder's web key. Production won't start without it                                 |
| `API_PHONE_KEY_HASH`, `API_PHONE_APP_KEY_HASH`     | `fly.toml` and Fly secret, already set | yes    | The iPhone app's key                                                                     |
| `FOUNDER_EMAILS`                                   | Fly secret                             | no     | A verified sign-in with one of these addresses is the founder                            |
| `FOUNDER_PRINCIPAL_ID`                             | Fly secret                             | no     | The same, by account id                                                                  |
| `API_SERVICE_KEYS`                                 | Fly secret                             | no     | Narrow keys for the live room, instead of `API_WRITE_TOKEN`                              |
| `RETENTION_PURGE_EVERY_S`                          | `fly.toml`                             | no     | How often deleted customer places are erased. Default 6 h, 0 stops it                    |
| `RETENTION_PURGE_FOUNDER`                          | `fly.toml`                             | no     | `true` also erases the founder's deleted places. Default off                             |
| `CUSTOMER_MIN_AGE` and the other `CUSTOMER_*` caps | `fly.toml`                             | no     | Age 18, 200 new accounts, 10 builds and 20 scans a day, 25 places                        |

`FOUNDER_EMAILS` is optional because the founder can link a sign-in without it: in the browser that
already has the web key, open Places, **Sign in**, then **Use my existing places** (also on the empty list, after **Start empty**). From then on that
sign-in opens the same places on any device. Until then the saved key keeps working by itself.

## Turn it on

1. Migrations `0057` and `0058` run in the deploy's release step. Both only add; existing rows get the
   founder as owner.
2. Deploy the API and the web app from the same commit. The older web app doesn't send its key on
   every read, so its globe and gallery stay empty in `compat`.
3. Check, with nothing signed in:

   ```bash
   API=https://twin-api.fly.dev/api/v1
   for path in captures sites jobs scenes; do curl -s -o /dev/null -w "$path %{http_code}\n" $API/$path; done
   curl -s -o /dev/null -w "made-up key %{http_code}\n" -H "Authorization: Bearer junk" $API/captures
   ```

   All five answer 401. With the web key (read it from the environment, never type it into a command)
   `captures` and `scenes` answer 200 and list every place.

4. Open the web app in the browser with the saved key: every place is there. On the phone: open a
   finished scan, then start and stop a short one.

## Turn it off

Set `SCAN_LOCKDOWN = "off"` in `fly.toml` and deploy the API. No data changes and nobody signs in
again. To go back further, redeploy the earlier commit: it ignores the new columns, whose database
default is the founder. Don't run the down migrations: they drop customer accounts.

Once customers have places, don't go back to a commit from before the gate. It would show their
places to anyone.

## Tools

`tools/captures/fetch_capture.py`, `attach_sidecars.py` and `estimate_scale.py` read the API with
`API_WRITE_TOKEN` from the environment. Without it they answer 401 in `compat` and `full`.

## Phone sign-in

The iPhone app signs in with an emailed code (Settings › Account) and then sends that sign-in
instead of the shared phone key, so a customer's scans belong to their account. Without a sign-in
it keeps using the shared key.

- Install a build with sign-in, scan once signed in and once signed out, then set `full`.
- Apple and Google stay hidden until Neon Auth holds both keys. Then set
  `HEX_SIGN_IN_PROVIDERS: "google,apple"` in `apps/ios/project.yml` and build. Apple needs a
  Services ID, a Team ID, a Key ID and its `.p8` key, entered in Neon Auth, not in this repo.
- Neon returns those sign-ins to `/signed-in.html` on the website, which opens the app.

## Web sign-in goes through this site

The website calls `/neon-auth/…` on its own address (`functions/neon-auth/[[path]].js`), which forwards the ten
routes it uses to Neon Auth. iPhone browsers refuse cookies from another site, so calling Neon directly signed people
out on reload. `deploy.yml` builds the site with `VITE_NEON_AUTH_URL=/neon-auth` and pins the forwarder to fly.toml's
`CUSTOMER_AUTH_BASE_URL`. The API and the phone app still use Neon's address.

- A new site address (custom domain, preview) must be added to Neon Auth's trusted domains first, or every step is
  refused.
- Neon sees Cloudflare's address instead of the visitor's, so its own per-address limits are shared.
- Check: `curl https://<site>/neon-auth/get-session` answers `null`; `/neon-auth/ok` answers 404.
- Roll back: build with `VITE_NEON_AUTH_URL` set to Neon's address. Everyone signs in again.
