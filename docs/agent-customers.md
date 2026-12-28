# The modeling agent for customers

Approved by Harrison on 2026-12-28 ("Yes, build all three"). This is the shared design for the five parallel
pieces. Change it first when an interface has to change. Related: [mcp-tools.md](mcp-tools.md),
[agent-runner.md](agent-runner.md) (the home runner, which stays on Harrison's own places).

## Three routes, one path to the model

| Route      | Who thinks                                | Who pays for the model | Where it runs           |
| ---------- | ----------------------------------------- | ---------------------- | ----------------------- |
| `ours`     | Opus 5.6 builds, Astra 6.3 final touches  | us, capped             | our loop, Modal Sandbox |
| `claude`   | stock Claude Code, the person's own login | the person             | a Modal Sandbox we host |
| `computer` | the person's own Codex or Claude Code     | the person             | their own computer      |

Every route does the same thing: a **place key** for one place, the **kit** (below) to pull training photos and
check work, and `propose_model`, where the measured judge decides. No route writes versions any other way. No
route ever gets a held-out frame, an API token of ours, or another place.

## Who can use which route

Harrison, 2026-12-28: scanning has a free tier, and a build we run is something people **pay** for when they have no
Claude or ChatGPT subscription of their own.

| Route      | Free account                          | What it costs the person                           |
| ---------- | ------------------------------------- | -------------------------------------------------- |
| `ours`     | not available (`plan_required`)       | one paid build credit                              |
| `claude`   | available, within a monthly allowance | nothing to us; their own Claude plan is used       |
| `computer` | available, within a monthly allowance | nothing to us; their own Claude or ChatGPT plan is |

- **Never put `claude` or `computer` behind a paid plan.** OpenAI's terms bar charging for the use of someone's own
  plan. The allowance only bounds our own cost (machine time and the judge).
- Credits are the one interface to pricing. A monthly plan, a single purchase or a gift each adds an
  `agent_credits` row; a run holds one, spends it on its first model call that succeeds, and gives it back if it
  ends before that or fails through our fault. So prices can change without touching runs.
- There are no free builds. No payment system is chosen yet, so nothing sells credits: only the founder can grant
  them, and `AGENT_CUSTOMERS` stays off for customers.

## Rules that come from the providers' terms

Source: <https://code.claude.com/docs/en/legal-and-compliance> (read 2026-12-28).

1. Route `ours` never runs Claude Code, the Claude Agent SDK or Codex. It calls the Claude Messages API and the
   OpenAI Responses API with our keys. Hosting Claude Code forbids paying for the person's usage in it.
2. Route `claude` installs Claude Code as published and changes nothing in it. No managed setting, environment
   variable or network rule may remove or block a sign-in method (Claude account, Console, API key, Bedrock,
   Google Cloud, Foundry). So that machine's outbound network is open.
3. We never collect, store or pass on a Claude login. The person's browser talks to the machine directly, not
   through our API. The login lives in a RAM disk (`CLAUDE_CONFIG_DIR` on tmpfs), is never in a snapshot, volume,
   save or log, and dies with the machine. Terminal output is never recorded.
4. The person starts every `claude` session. Nothing of ours starts one in the background or restarts it.
5. The name "Claude Code" appears only as plain text, never as a logo or as part of our product's name.
6. Hosted Codex and "Sign in with ChatGPT" are not offered. ChatGPT users take route `computer`.
7. Harrison's personal plans never touch a customer's place (unchanged).

## Runs (API)

Table `agent_runs` (migration `0064_agent_runs`, after `0063_bridge_requests`; `claude/feat-improve-reuse2` also
has a 0064 on 0063, so whichever is released second changes its `down_revision`):
`id, scene_id, owner_id, route, status, reason, cap_microusd, key_id, consent_seq, sandbox_id, heartbeat_at,
created_at, started_at, ended_at, first_version, last_version, save_key, credit_id`.

- `route`: `ours | claude | computer`. `status`: `queued | starting | running | paused | done | failed | cancelled`.
- `reason` is a short code: `cap_reached, daily_cap, plan_required, allowance_used, plan_limit, idle, max_age, agent_disabled,
no_gain, provider_error, refusal, machine_lost, cancelled`. The website maps codes to words.
- One live run (`queued, starting, running`) per place, enforced by a partial unique index.
- Switching the agent off, deleting the place or closing the account cancels the run, kills its sandbox and revokes
  its key in the same request. A sweeper repeats that every minute for anything missed.
  It also frees a held credit whose run is gone, since deleting a place deletes its runs. Charges stay, without
  the place's id, so deleting a place can't reset the day's total.

Table `agent_charges`: `id, run_id, scene_id, at, kind (model|machine|judge), provider, model, units (JSON token or
second counts), reserved_microusd, actual_microusd, state (reserved|settled|unknown)`. Money is integer micro-dollars.

Table `agent_credits`: `id, owner_id, source (plan|purchase|grant), reference (unique per source), state
(available|held|spent|revoked), created_at, expires_at`. One row is one build; `agent_runs.credit_id` points to it.

| Route (all under `/scenes/{id}/agent`)      | Caller                | Does                                                    |
| ------------------------------------------- | --------------------- | ------------------------------------------------------- |
| `GET /options`                              | owner                 | per route: available, why not, builds or allowance left |
| `POST /runs` `{route, client?}`             | owner                 | starts a run; answers 409 with a reason code            |
| `GET /runs`, `GET /runs/{run}`              | owner                 | state, spend, versions; polled every 2 s                |
| `DELETE /runs/{run}`                        | owner                 | cancels                                                 |
| `POST /runs/{run}/terminal`                 | owner, route `claude` | a short-lived direct link to the machine, never logged  |
| `POST /runs/{run}/claim`                    | runner service key    | takes a queued run and returns its place key, once      |
| `POST /runs/{run}/charges`, `PATCH .../{c}` | runner service key    | reserve before a paid call, settle after it             |
| `POST /runs/{run}/state`                    | runner service key    | `running`, or an end status with its reason             |

Consent is per route, because each sends the photos somewhere different. `PUT /enabled` takes `{enabled: true, source, route,
textVersion}` and appends to `agent_consents` (new nullable columns `route`, `text_version`). It counts while it is newer
than the last withdrawal and its version is the current one (`CONSENT_TEXT` in `services/agent_runs.py`). `GET /options`
answers `consentVersion` and `consented` per route, apart from `available`; `POST /runs` answers 409 `consent_required`.
A yes without a route keeps its old meaning and starts no customer run.

A run's own place key uses three routes that name neither the place nor the run. The API finds the run from the key,
so a key can't name another run. A key made by hand has no run and gets 404 `no_run`.

| Route                  | Does                                                |
| ---------------------- | --------------------------------------------------- |
| `GET /agent/run`       | the run's id, route, status, reason, cap and spend  |
| `POST /agent/run/save` | a presigned PUT for the work folder, 200 MB at most |
| `POST /agent/run/beat` | heartbeat and state; answers whether to stop        |

A revoked key gets 401 on all three, which the kit treats as "stop".

Contracts (camelCase on the wire, `schemas/agent_run.py`):

- `POST /runs` answers `{run, placeKey}`. `placeKey` is set only for `computer`, shown once and never on a GET. The
  API puts the key of a `claude` run straight into its machine. `claim` makes the key for `ours`, so no key sits in
  a queue; claiming again after a lost machine revokes the earlier key.
- Reserve: `{id, kind, provider, model, units}`, answered by `{id, reservedMicrousd, leftMicrousd}` or 409
  `cap_reached` / `daily_cap`. The caller picks `id` (a UUID), so a retried request reserves once. Settle:
  `{units}` or `{unknown: true}`. **The server prices units**; a caller never sends money. `units` for a model:
  `inputTokens, cacheWriteTokens, cacheReadTokens, outputTokens`; for a machine: `coreSeconds, gibSeconds`. An actual
  cost above its reservation is recorded as it is, and the next reservation sees it.
- Beat: `{state: "running" | "paused" | "done", reason?}`, answered by `{stop, reason}`. For `ours` the state is ignored, since
  the agent's own shell holds that key: only the runner's `state` route moves that run. Leaving the shell of a hosted machine is `done`.
- Any call with the key of a `claude` or `computer` run counts as a heartbeat. Silence never ends a `computer` run, since a laptop sleeps and a stock
  client sends no beats: that run ends when the owner stops it or its key expires. A run of ours that hasn't started
  after 30 minutes fails as `machine_lost` and gives its credit back.
- The monthly allowance counts only runs that cost us something and did not fail through our fault.
- The runner rides out an API restart (up to 15 minutes) and a busy provider (up to 10) before it gives up.
- Three proposals in a row without a gain end that model's part, not the run: the finishing model still gets its turn.
- `propose_model` with a run's key reserves and settles its judge call on the run as well as on the scan's cap.

- New owner routes go in `CUSTOMER_ROUTES` with a signed-in test each. The runner gets its own service scope
  (`agent-runner` in `SERVICE_SCOPES`) that reaches only the charges and state of a run, never scans or accounts.
- A run's place key has `place:read` and `model:propose`, is tied to the run, and is revoked when the run ends.
- The queue is the table. `POST /runs` spawns `run_ours` on Modal and the sweeper respawns a run that never started.
  So a new place needs no list anywhere: the owner's yes and a run are enough.

## Money

Settings: `AGENT_CUSTOMERS=off|owner|on` (off by default; `owner` = the founder's account only),
`AGENT_RUN_CAP_CENTS=500`, `AGENT_DAILY_CAP_CENTS=5000`, `AGENT_OWN_AI_RUNS_PER_MONTH=4`, `AGENT_MACHINE_IDLE_MIN=30`,
`AGENT_MACHINE_MAX_HOURS=24`. Every number stays a setting: the allowance and prices are not decided yet. The
founder's own places need no credit.

- **Reserve, then call, then settle.** The reservation is the worst case: counted input tokens plus `max_tokens` of
  output at the list price. A reservation that would pass the run cap or the daily cap is refused inside one
  locked transaction, so parallel calls cannot slip through. A call with an unknown outcome keeps its reservation.
- Prices live in one table with their source and date. An unknown model has no price and is refused.
- Machine time is charged by the second, judge calls by `AGENT_JUDGE_CENTS`.
- At a cap the run ends with `cap_reached` and keeps its best version. It still spends its credit, because work
  was delivered; a run that ends `provider_error`, `refusal`, `machine_lost` or `daily_cap` without a kept version does not.
- Route `claude`: only machine time and the judge count. Route `computer`: only the judge.

## The kit (`tools/agent-kit`, command `worldops`)

Plain Python 3.12, installable alone, with no secrets and no code from the API. The same version in all three routes.

- `worldops pull`: training photos, depth, poses, photo mesh and current model into `./training` and `./scene.json`.
- `worldops check`: renders the scene at training cameras with the judge's renderer and metrics, side by side PNGs.
- `worldops propose`: validates and sends `scene.json` with its meshes. Meshes never pass through a model's context.
- `worldops feedback`, `worldops log "..."`, `worldops save`, `worldops status`. With a key that has no run, `save` and
  `status` say so and the other commands still work.
- Reads `WORLDOPS_PLACE_KEY` and `WORLDOPS_URL`. Never prints the key.
- Ships `AGENTS.md` and `CLAUDE.md` with the goal, the file format, what the judge measures and the tools. They set
  the goal and the facts and leave the method to the agent.
- Reuses `scene_parts.py`, `photo_patch.py`, `asset.py`, `rendering.py` and the metric code from `tools/live/agent`;
  a test keeps the copies identical, as `held_split.py` does.

## Piece by piece: who owns which files

| Piece | Branch                      | Owns                                                                                                                                                                                                    |
| ----- | --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0     | `codex/agent-customers`     | this file, migration 0064, `models/agent_run.py`, `schemas/agent_run.py`, settings                                                                                                                      |
| 1     | `codex/agent-runs-api`      | `api/v1/agent_runs.py`, `services/agent_runs.py`, `services/agent_money.py`, gate entries, `schemas/agent_run.py`; small joins in `place_keys.py`, `modeling.py`, `place_retention.py`, `api/v1/mcp.py` |
| 2     | `codex/agent-kit`           | `tools/agent-kit/**`                                                                                                                                                                                    |
| 3     | `codex/agent-cloud-runner`  | `tools/agent-cloud/**`: the loop, `run_ours`, its sandbox image                                                                                                                                         |
| 4     | `codex/agent-hosted-claude` | `tools/agent-machine/**`: image, terminal, lifetime; `services/agent_machines.py`                                                                                                                       |
| 5     | `codex/agent-customers-web` | `apps/web/src/scene/agent/**`, `AgentCard.tsx`, their tests                                                                                                                                             |

Piece 0 lands first. Pieces 1 to 5 start from it and only add files outside their list after asking here.

### Piece 3, the cloud runner

- The loop runs in a Modal Function with our keys. The agent's shell runs in a **separate** Modal Sandbox that holds
  the kit, Blender, three.js, git and the run's place key, and nothing else of ours.
- The sandbox's network allows only our API, our storage host, PyPI and npm. Photos in a scan can carry text that
  tries to steer the agent, so an open network would be a way out for the scan.
- The model gets three tools: `shell`, `view_image`, `finish`. No fixed pipeline.
- Opus 5.6 needs streaming, adaptive thinking, history that is only ever appended to, prompt caching, a handled
  `refusal`, and 30-day retention on our organization. Long runs compact by starting a new conversation from
  `notes.md`.
- Astra 6.3 then gets the same sandbox, a small separate share of the cap, and the same judge.
- Stop on: cap, agent off, cancel, 90 minutes, or two proposals in a row without a gain.

### Piece 4, hosted Claude Code

- One Sandbox per run: Claude Code from the official installer, the kit, Blender, and a terminal server bound to
  one port. `/work` is ordinary disk; `$HOME` and `CLAUDE_CONFIG_DIR` are tmpfs.
- The browser connects straight to the Sandbox with a Modal connect token. Our API only mints that link.
- `worldops save` runs every five minutes and at the end, from `/work` only. A test plants a fake login in every
  place Claude Code can write one and proves that no save, log or snapshot contains it.
- When the plan's limit is reached, Claude Code says so and the run goes to `paused` (`plan_limit`). The work is
  saved. Continuing later opens a new machine with the same `/work` and a new sign-in.

### Piece 5, the website

Short words, no explainers. Where should it run: **WorldOps**, **My Claude**, **My computer**. Consent is asked per
route and stored with the text's version:

- `ours`: photos go to Anthropic and OpenAI. Anthropic keeps them for 30 days, longer if flagged or required by law.
- `claude`, `computer`: photos go to your own account, under its privacy settings.

The panel shows state, spend, the version list with before and after, Stop, and what to do when paused.

## Putting it live

1. Modal secret `agent-models`: `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`, each from an account with a monthly limit.
   Harrison makes it, so nobody else handles the keys.
2. Modal secret `agent-runner`: `AGENT_RUNNER_KEY` (a new random key), `WORLDOPS_URL` and `OBJECT_STORAGE_PUBLIC_URL`.
3. API secrets: add `agent-runner=<sha256 of that key>` to the existing `API_SERVICE_KEYS`, which holds the live room's key
   too. Set `PUBLIC_API_BASE` to the API's https address.
4. `modal deploy tools/agent-cloud/cloud.py`, then `python tools/agent-machine/image.py`.
5. A Neon branch as a backup, then the API with migration `0064_agent_runs`, then the website.
6. `AGENT_CUSTOMERS=owner` for Harrison's account only. `on` needs his yes (below).

Off again: `AGENT_CUSTOMERS=off` ends every live run within a minute and stops its machine.

## Done when

1. Every gate in `AGENTS.md` passes on the joined branch, plus browser tests of all three routes with fakes.
2. A second customer, a stale key, a cancelled run's key and a signed-out visitor reach nothing (tested on every
   new route, with the number of routes walked printed).
3. A load test with parallel reservations never passes a cap by one micro-dollar.
4. From inside each sandbox: no key of ours, no held-out frame, no other place, no Modal or cloud metadata access.
5. Real runs on three places, one per route at least. On two or more the model measures better than the automatic
   3D on the held-out photos, and it is worse on none. Test spend stays under $25 in total.
6. Harrison says yes to `AGENT_CUSTOMERS=on`. Until then it is `off` or `owner`.
