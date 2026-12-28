# Place tools over MCP

"The customer's own agent, our tools." A customer points their own agent (Claude, ChatGPT or any MCP client) at
one of their places. The agent reads the scan and proposes better models of it. Our judge decides which proposals
are kept. A hosted agent machine will use the same tools later.

A customer's place is modeled only through the customer's own agent with these tools. Our runner's personal Claude
and ChatGPT plans never work on it (legal requirement B1, [agent-runner.md](agent-runner.md)). Every place starts
with its agent off. The owner's yes (`PUT /scenes/{id}/agent/enabled`) is recorded in `agent_consents`, and until
then every tool except `place_summary` answers `agent_disabled`.

## Endpoint and auth

- `POST https://<api>/api/v1/mcp`: MCP Streamable HTTP, stateless (2025-06-18; 2025-03-26 and 2025-11-25 are
  accepted too). Each JSON-RPC request gets one JSON response, except `propose_model`,
  which answers as a short event stream because judging can take minutes. There is no `Mcp-Session-Id`, so any API
  machine can answer any call. `GET` and `DELETE` return 405, batches are refused, and a request with an
  `Origin` outside `API_CORS_ORIGINS` gets a 403.
- `Authorization: Bearer wo_pk_…` is a **place key**: `wo_pk_` plus 43 URL-safe characters, for one place. Only
  its SHA-256 is stored (`place_keys`). An unknown, expired or revoked key gets a 401. The key's place is the only
  place: no tool takes a place id. The owner issues and revokes keys with `POST`/`DELETE /places/{id}/keys`. A key
  reaches this endpoint and a few reads of its place (`app/services/place_keys.SCOPES`), none with keyframe pixels,
  because some keyframes are held out to judge proposals. Anything else is a 403.
- Scopes: `place:read` (every tool except `propose_model`) and `model:propose` (`propose_model`). `tools/list`
  shows only the tools the key's scopes allow.

## Tools

| Tool                | What it returns                                                                                       |
| ------------------- | ----------------------------------------------------------------------------------------------------- |
| `place_summary`     | Scans, extent, training/held-out frame counts, current version and metrics, budget left, agentEnabled |
| `list_frames`       | Training frames only, paged (`cursor`, `limit` ≤ 50): id, pose, time                                  |
| `get_frame`         | 15-minute presigned links to a training frame's JPEG and uint16 depth grid, intrinsics, pose          |
| `get_photo_mesh`    | The photo mesh levels and a 15-minute GLB link to one (`lod`, coarsest by default)                    |
| `get_current_model` | The latest committed version: objects with ids, element ids, parts, hints, box, footprint, meshPath   |
| `propose_model`     | Judges a whole candidate (`triangles-v1`/`photo-v1`). Metrics, verdicts, worst regions, committed?    |
| `get_feedback`      | The last judgement's worst regions and coarse error-map image links                                   |
| `log_step`          | Writes a short note to the place's agent log                                                          |

- Every call writes a step (tool, note, cost in cents, time, key) that the owner can see in
  `GET /scenes/{id}/agent`. Refused calls are recorded too. While the owner has the agent switched off, every tool
  except `place_summary` answers `agent_disabled`.
- `propose_model` reserves the judge's cost against the scan's 500-cent cap before it runs (`budget_exhausted`),
  and refuses while the runner holds a lease (`agent_busy`). It commits only through the ratchet used by
  `POST /agent/versions`: a gain beyond the measured noise, no metric worse beyond it, and an unchanged model head
  and evidence partition. The author is always `customer` and the reviewer the judge. Nothing the caller sends can
  approve its own proposal. The owner's offsets and hidden flags stay attached to each object id, and a proposal
  that renames an unchanged object is refused (`unstable_id`).

## Objects

Separate objects come only from the modeling agent, on places where the person said yes. Plain scans are not split.
Each object can carry hints for the live-camera and robot threads. Unknown is null.

- `class`: a free string such as chair, table, door or rock. The element's `class` is this hint, or else the
  object's name.
- `movable`: true, false or null.
- `material`: wood, metal, fabric, soil, stone, glass, plastic, other, or null.
- `hinge`: for doors, left, right, top or null.

`propose_model` and the runner set them. An owner edit can change `movable` and `class`
(`POST /agent/versions/{n}/edits` with `{"id", "movable"?, "class"?}`). Those values are then pinned: later
proposals keep the owner's values.

The server adds two fields to each object's element:

- `box`: a gravity-aligned oriented box (`center`, full `size`, and a `rotation` about +Y only).
- `footprint`: the floor polygon `[[x, z], ...]`, the convex hull counter-clockwise in (x, z).

Both are in place metres with +Y up, computed from the object's geometry with the owner's offset applied.

`GET /scenes/{id}/agent/versions/{n}/elements/{key}/mesh` returns one object's full triangle mesh. It is in place
metres with +Y up, which is gravity-aligned, and has the offset applied. Without mesh bytes the object's box parts
are used. The format is `triangles-v1` (`X-Mesh-Format`) up to 1 MB, otherwise an indexed binary GLB (glTF is +Y up
in metres too). `?format=triangles-v1|glb` forces either one.

The route accepts the owner's token, or a place key with `place:read` for that same place while the agent is on.
Keys stay stable across versions, so `{key}` names the same object in every version.

Commit check: when two movable objects overlap each other or a shell object by more than 1 cm, the commit still
goes through, but a `warning` step is written. The warning is also listed in the publication's and
`propose_model`'s `warnings`. Box parts are the collision proxies, and hidden objects are skipped.

## Held-out frames

A frame is held out when the first byte of the SHA-256 of its stored keyframe bytes is divisible by 4. The hash is
computed in Postgres, so the split is the same on every machine. Held-out frames never appear in a listing or a
link. `get_frame` on a held-out id gives the same answer as on an id that does not exist. All links are presigned
GETs under `scenes/<place>/mcp/`. The judge's held photo and render pairs are stored under
`scenes/<place>/agent/judge/` for the owner's compare view (`GET /agent/versions/{n}/compare`). A builder only gets
greyscale error maps of 16 × 12 cells.

The runner splits frames by the same rule. It reads the digest from each preview's `X-Keyframe-SHA256` header (`held_split.py`, the same file in both), so the two splits never disagree.

## Connecting the judge

`judge_place` in the runner's Modal app (`tools/live/agent/modal_app.py`). Deploy it with
`cd tools/live && uv run modal deploy --name hex-agent agent/modal_app.py`, then set `AGENT_JUDGE_APP=hex-agent` on
the API (`AGENT_JUDGE_CENTS`, default 10, is reserved per proposal). The API also needs `MODAL_TOKEN_ID` and
`MODAL_TOKEN_SECRET`. While `AGENT_JUDGE_APP` is unset, `place_summary` says `judgeConnected: false` and
`propose_model` answers `judge_unavailable` before it reserves anything. A judgement takes one to a few minutes, so
`propose_model` answers as an event stream with a sign of life every 10 seconds.

## Whose places the home runner works on

The runner on HWGeekom uses our personal Claude and ChatGPT plans, so `POST /agent/claim` refuses its token on any
place we don't own, whatever the owner said yes to. Customers bring their own agent through this endpoint.

## Not connected yet

- **Adding it to Claude or ChatGPT as a custom connector**: not built. People use their own plan through Codex or
  Claude Code instead ([agent-customers.md](agent-customers.md)).
  The plan is to add the endpoint URL as a custom (remote MCP) connector. Whether the place key can be sent as a
  static bearer token, or the connector requires OAuth, is one of the open questions. We do not build a customer
  sign-in or a hosted login for this.
