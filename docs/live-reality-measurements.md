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
