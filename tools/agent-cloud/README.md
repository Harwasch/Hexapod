# Customer builds on our keys

[Shared design](../../docs/agent-customers.md) · [Place tools](../../docs/mcp-tools.md)

`cloud.py` defines the Modal app `agent-cloud`. Its Function takes
`run_ours(scene_id, run_id)`. The ids are UUIDs or UUID strings. The
secret `agent-models` supplies `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`. The secret `agent-runner`
supplies `AGENT_RUNNER_KEY` (the scoped service bearer), `WORLDOPS_URL` (the kit URL on the API
host) and `OBJECT_STORAGE_ENDPOINT_URL` (the host serving signed training downloads). The Anthropic
organization must have [30-day retention](https://platform.claude.com/docs/en/models/opus-5-6/overview).
The runner cannot set that on individual requests.

Only the place key and kit URL enter the Sandbox environment. The Function stages the
installable sibling `agent-kit` so it can build the Sandbox image from those files alone.
The kit's `AGENTS.md` goes in `/work`. The [outbound policy](https://modal.com/docs/guide/sandbox-networking)
checks HTTPS hosts and blocks unmatched connections and DNS lookups. Keep Modal 1.7.1
here. The hosted terminal's 1.5.5 lacks `OutboundRoute.https`, which checks the Host
header against the domain requested for the connection.

## Run contract

- The runner service bearer calls `claim`, `charges` and `state` under
  `/api/v1/scenes/{scene}/agent/runs/{run}`. Claim returns the place key once. A failed
  claim ends this invocation without changing the run. Only `state` reports the Sandbox
  id, running status and final outcome. Either provider's refusal ends the Function
  with `refusal` and reports the same reason to the API. The API returns the credit
  if the run kept no version.
- The place key reads `GET /api/v1/agent/run` and posts `{"state":"running"}` to
  `/api/v1/agent/run/beat`. A revoked or unbound key stops the worker. The runner tries
  `worldops save` before the terminal state revokes the key. Cancellation skips that save.
- On transport failures and HTTP 502–504 the runner retries API requests for up to
  15 minutes. A reservation keeps its UUID across retries. A claim conflict after a
  lost response leaves recovery to the sweeper.
- Each provider attempt gets a new reservation. An HTTP 429 or 529 before streaming
  settles zero usage. Unknown outcomes keep the reservation. The runner honors
  `Retry-After` and allows ten minutes for provider recovery. A daily cap ends the
  run with `daily_cap` so the API can return the credit if there is no kept version.
- The Sandbox uses ten-minute reservations. Renewal starts one minute before each
  boundary. A delayed response can cross a boundary during an API outage. The runner
  settles elapsed seconds and releases unused time on shutdown.
- Astra gets 15% of the budget left after the first machine reservation. Before each
  model reservation the runner checks the counted input, including images, against
  the stage allowance. It budgets every Opus input token as a five-minute cache write.
  Astra uses [explicit mode without breakpoints](https://developers.openai.com/api/docs/guides/prompt-caching).
  Keep the preflight rates in `runner/money.py` aligned with the API's standard rates.
  Only the API prices charges and enforces the run and daily caps.
- Each model stops after three consecutive proposals without a gain. Run one
  foreground proposal per command. The runner compares feedback ids and versions
  after shell calls. Failed judges can leave reservations, and snapshots cannot
  recover the order of mixed gains and misses in a single command.

## Continuing a conversation

Opus requests up to 32,000 output tokens and Astra up to 16,000. If the full request
would exceed the allowance, the runner checks 8,000 before ending that stage.
At 150,000 input tokens each model gets a turn to update `notes.md`. The next
conversation starts from those notes in the same workspace.

[Anthropic's stop reason guide](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons)
distinguishes continuing text from retrying a cut-off tool call.
[Fine-grained tool streaming](https://platform.claude.com/docs/en/agents-and-tools/tool-use/fine-grained-tool-streaming)
can deliver incomplete JSON. The runner checks the complete argument stream against
the tool schema before execution.
[OpenAI's reasoning guide](https://developers.openai.com/api/docs/guides/reasoning)
describes incomplete responses and replay of reasoning items.

Both providers recommend more output room when possible. Within these limits the
runner asks for smaller steps. It appends text and reasoning with a continuation
request, or retries from the last complete history if the truncated turn contained
a tool call. No tool from a truncated turn runs. Earlier messages stay intact.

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
