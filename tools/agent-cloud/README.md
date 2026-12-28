# Customer builds on our keys

[Shared design](../../docs/agent-customers.md) · [Place tools](../../docs/mcp-tools.md)

`cloud.py` defines the Modal app `agent-cloud`. Its Function takes
`run_ours(scene_id, run_id)`. The ids are UUIDs or UUID strings. The
`agent-runner` Function secret supplies `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `AGENT_RUNNER_KEY`
(the scoped service bearer), `WORLDOPS_URL` (the kit URL on the API host) and
`OBJECT_STORAGE_PUBLIC_URL` (the host serving signed training downloads). The Anthropic
organization must have [30-day retention](https://platform.claude.com/docs/en/models/opus-5-6/overview).
The runner cannot set that on individual requests.

Only the place key and kit URL enter the Sandbox environment. The Function stages the
installable sibling `agent-kit` so it can build the Sandbox image from those files alone.
The kit's `AGENTS.md` goes in `/work`. The [outbound policy](https://modal.com/docs/guide/sandbox-networking)
checks HTTPS hosts and blocks unmatched connections and DNS lookups.

## Run contract

- The runner service bearer calls `claim`, `charges` and `state` under
  `/api/v1/scenes/{scene}/agent/runs/{run}`. Claim returns the place key once. A failed
  claim ends this invocation without changing the run. Only `state` reports the Sandbox
  id, running status and final outcome. Either provider's refusal ends the Function
  with `refusal` and reports the same reason to the API. The API returns the credit
  if the run kept no version.
- The place key reads `GET /api/v1/agent/run` and posts `{"state":"running"}` to
  `/api/v1/agent/run/beat`. A revoked or unbound key stops the worker. The kit handles
  saves. Neither the key nor the cap is a Function argument.
- Each reservation has a fresh UUID. Only charge requests retry after transport failure,
  reusing that id. The API prices token counts and core and GiB seconds. Lost outcomes
  settle with `unknown` set to true. If the quoted price exceeds a model's share, the
  runner settles zero units without calling the provider. The server enforces both
  caps and charges the judge on `propose_model`.
- Reserve up to 90 minutes of Sandbox time before launch and settle elapsed seconds on
  termination. Astra gets 15% of the remaining model budget. The runner reserves Opus
  input at the five-minute write rate because every token can miss the cache. Astra uses
  [explicit mode without breakpoints](https://developers.openai.com/api/docs/guides/prompt-caching)
  to avoid cache writes. Both models restart from `notes.md` at 64,000 counted input tokens.
- Run one foreground proposal per command. The runner compares feedback ids and versions
  after shell calls. If the version stays fixed it uses the change in reserved judge
  cents to count multiple attempts. Failed judges can leave reservations, and snapshots
  cannot recover the order of mixed gains and misses in a single command.

## Local checks

Run from this directory with Python 3.12. Tests use fake transports and a fake Sandbox.
They verify SDK request bodies and policy configuration. Live egress, image installation,
organization retention and the joined API still need separate verification.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest -q
```
