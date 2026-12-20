# Live Reality · room measurements

2026-12-19 · hwgeekom · Intel(R) Core(TM) Ultra 9 285H · Linux 7.0.0-38-generic

Loopback, Chromium at 1440 × 900, SwiftShader, LiveKit SFU. The simulated phone and the go2rtc synthetic RTSP camera run together. Each pin settles for 2.5 seconds before a 10-second window. Reproduce with `tools/live/bench/run.sh`.

## Latency in ms (p50 / p95)

The publisher stamps Unix ms before packing. The browser records data arrival and the return of the first Three.js render call after applying the packet. This includes frame scheduling and draw submission. Display scanout is outside the measurement. Both endpoints use the host clock.

| Preset | Topic | Count | Send to draw | Receive to draw |
| ------ | ----- | ----: | -----------: | --------------: |
| Idle   | pose  |   200 |      10 / 27 |          9 / 25 |
| Watch  | pose  |   600 |      15 / 17 |         13 / 16 |
| Live   | pose  |   389 |    103 / 295 |        97 / 291 |
| Live   | mesh  |    98 |    107 / 314 |       101 / 305 |
| Scan   | pose  |   389 |     91 / 222 |        86 / 219 |
| Scan   | mesh  |    96 |     88 / 230 |        84 / 223 |

## Received Mbit/s

Video uses the delta of inbound-rtp bytesReceived in browser WebRTC stats per subscribed track. Data counts application payload bytes by sending participant, including depth, control and timing. Transport overhead and background raw upload are excluded. The fixed camera sees a static scene. Encoder ceilings do not prescribe actual content rates.

| Preset | Sensor      | Video |  Data | Total |
| ------ | ----------- | ----: | ----: | ----: |
| Idle   | iPhone      | 0.072 | 0.004 | 0.076 |
| Idle   | Tapo · East | 0.002 | 0.004 | 0.006 |
| Watch  | iPhone      | 0.924 | 0.088 | 1.013 |
| Watch  | Tapo · East | 0.073 | 0.012 | 0.084 |
| Live   | iPhone      | 2.250 | 0.904 | 3.154 |
| Live   | Tapo · East | 0.360 | 0.013 | 0.373 |
| Scan   | iPhone      | 2.711 | 0.950 | 3.661 |
| Scan   | Tapo · East | 0.368 | 0.013 | 0.381 |

## T4 · Live Reality View

2026-12-19 · hwgeekom · Intel Core Ultra 9 285H · Linux · Chromium 1440 × 900 ·
SwiftShader · loopback LiveKit and Postgres. Five independent room runs,
one Playwright worker. Simulated fixed Tapos (two RGB views) and a parked
phone (RGB plus 80 × 60 axial depth). The hub processes 384 × 216 sensor frames
at a nominal 5 Hz before publishing the video preview. No network models.

| Measure                                     |   N |    p50 |    p95 | Pass line         |
| ------------------------------------------- | --: | -----: | -----: | ----------------- |
| First person frame to first observed draw   |   5 |  74 ms | 241 ms | < 1 s             |
| Observed person frame to draw               | 198 |  78 ms | 182 ms | < 1 s             |
| Drawn foot position vs scripted position    | 198 | 3.0 cm | 7.7 cm | ~15 cm            |
| Chair move to persisted rebuild and publish |   5 | 795 ms | 811 ms | 5/5 caught, moved |
| Predicted foot error, 100 ms held out       |  40 | 3.8 cm | 7.1 cm | Beats last seen   |
| Last-seen foot error, same frames           |  40 | 5.3 cm | 7.6 cm | Comparison        |

Stamp before simulating each frame. Match the first completed Three.js draw
submission for each displayed observed element version to the exact sensor
timestamp. The measurement includes processing, database commit, room delivery
and browser scheduling. It excludes display scanout. Samples superseded
before draw and predictions are excluded from the observed distribution.
The first appearance clock starts with the first frame containing the person.
Chair timing starts with the first frame showing the displaced chair. The
test checks the changed geometry and unchanged versions of all other tiles,
then replays the original belief and the current reconstruction. Browser
percentiles use nearest rank. The prediction comparison uses NumPy percentiles
on one deterministic replay with intermediate poses withheld from the filter.

A separate 2× screenshot run measured 114 ms to first appearance and
135 / 298 ms to draw over 34 observations, with 2.8 / 7.2 cm error and a
915 ms chair catch. Earlier 2× trials missed the targets (1,479 ms first
appearance under load and a 15.4 cm clipped entrance error). Processing now
precedes preview encoding, previews keep native resolution and clipped
silhouettes use foreground depth. The thresholds are unchanged.

[Live](images/live-reality/reality-live.jpg) · [Replay](images/live-reality/reality.jpg) ·
[Method and limits](DECISIONS/0021-t4-live-reality.md)

Reproduce from the repository root with the local room tools installed.

```sh
export E2E_PORT=5284 HEAVY_CPUS=4 TMPDIR="$HOME/.cache/live-reality-tools/tmp/t4"
mkdir -p "$TMPDIR"
heavy pnpm --filter @twin/web exec playwright test e2e/scene-reality.spec.ts --repeat-each=5 --workers=1
REALITY_SHOTS=1 heavy pnpm --filter @twin/web exec playwright test e2e/scene-reality.spec.ts
(cd tools/live && heavy uv run pytest -qs tests/test_reality.py)
```
