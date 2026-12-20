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

## T2 · Live build-up

2026-12-19 · hwgeekom · Intel Core Ultra 9 285H · Linux · CPU worker with four cores available · Chromium SwiftShader at 1440 × 900, 1×. Ten independent loopback scans with LiveKit, the simulated phone and the synthetic go2rtc camera. The viewer and worker joined before each scan. Both endpoints used the host clock.

| First draw      | p50 (ms) | p95 (ms) | Required (ms) | Passed |
| --------------- | -------: | -------: | ------------: | -----: |
| Projected photo |    596.5 |    1,062 |       < 2,000 |  10/10 |
| SPZ splat       |    5,103 |    6,373 |      < 30,000 |  10/10 |

Start at the simulated phone's first frame before rendering or encoding. Stop in Three.js `onAfterRender` for a textured patch with triangles or a Spark draw with active splats. This includes draw submission and excludes display scanout. The p50 is the median and p95 is nearest rank (the maximum here). Active counts grew in every scan, from a median of 13,258 at first draw to 26,371 when the test observed multiple tiles. The [2× photo](images/live-reality/keyframes.jpg) and [2× splats](images/live-reality/buildup.jpg) are from a separate run.

An earlier video-only trial missed the photo limit once at 4,043 ms. Another attempt failed during room startup before the first frame. The measured series above follows the [timestamp-paired startup still change](DECISIONS/0021-live-photo.md). No cloud or phone hardware measurements were taken.

```sh
cd apps/web
E2E_PORT=5282 HEAVY_CPUS=4 heavy pnpm --filter @twin/web exec playwright test e2e/scene-buildup.spec.ts --repeat-each=10 --workers=1
```
