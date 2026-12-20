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

## T5 · Agent model

2026-12-19 (Pacific) · hwgeekom · Intel Core Ultra 9 285H · Linux 7.0.0-38-generic · CPU · Simulated.
From `tools/live` run `HEAVY_CPUS=4 heavy uv run python -m experiments.agent --local`.
The fixed seeds cover exposure (±8%), Gaussian noise (σ 2/255) and JPEG quality 88 at 640 × 360.
Percentiles are p50 / p95. The spec sets a zero-regression gate for E3 and no numerical accuracy
thresholds for E1 or E2.

### E1 · Centres in scene metres

Two simulated Tapos and one phone, all with known calibration. Ten coloured boxes represent the
objects. The offline model receives RGB and named swatches. It segments connected regions and
triangulates their centroids from at least two views by least squares. The scorer alone receives
the reference coordinates. Found **10/10**. Euclidean centre error **0.72 / 3.84 cm**.
The largest error was **5.37 cm** on the clock. The model and triangulation took 226 ms in this run.

| Target | Estimated x, y, z (m)    | Error (cm) |
| ------ | ------------------------ | ---------: |
| Album  | −1.6590, 0.4987, −0.6441 |      0.619 |
| Case   | −0.8355, 0.4951, −0.6494 |      0.739 |
| Tin    | 0.0009, 0.4951, −0.6491  |      0.505 |
| Clock  | 0.7776, 0.4884, −0.6519  |      5.372 |
| Toy    | 1.6674, 0.4873, −0.6630  |      1.960 |
| Vase   | −1.6663, 1.4194, −1.4031 |      0.706 |
| Cup    | −0.8293, 1.4174, −1.4051 |      0.575 |
| Radio  | 0.0044, 1.4159, −1.4070  |      0.921 |
| Basket | 0.8330, 1.4155, −1.4003  |      0.545 |
| Stool  | 1.6670, 1.4143, −1.3988  |      0.911 |

**Claude and real-room E1 are unmeasured.** No Anthropic key was configured. With
`ANTHROPIC_API_KEY` set, omit `--local` to run the same simulated test using `claude-opus-5-5`.
This sends the fit images and catalogue to Anthropic. The response fixture tests parsing only.
The offline results depend on distinctive colours, visible targets and exact extrinsics.

#### Real-room protocol

1. Register both Tapos and the phone in the same metre frame. Mark origin and orthogonal X/Z
   baselines on the floor. Check calibration on independent marks and save poses, intrinsics,
   calibrated resolution, frame timestamps and synchronisation residuals.
2. Choose ten objects spanning sizes, repeated colours and partial occlusion. Define a centre on
   each bounding box. Plumb it to the floor, tape X and Z along the baselines and Y vertically.
   Have a second reader repeat the measurements. Record both readings and disagreement separately.
3. Keep the room static for a synchronized pair of Tapo frames and a short phone arc. With approval
   for external images, give the model only the frames and the object catalogue. Keep the tape
   sheet blind. Save detections, model ID, frame IDs and the triangulated centres before unblinding.
4. Score Euclidean error in cm against the mean of the two readings, report all ten rows, p50,
   p95, misses and swaps. Report calibration and tape uncertainty separately. Repeat after
   rearranging the room. Keep real, simulated and fallback results separate.

### E2 · Moved object

Ten single moves (Δx 0.46 m, Δz 0.28 m) and ten static controls, three views each. The expected
renderer gets the old oriented boxes. It ranks median normalized RGB errors inside their eroded
footprints, requiring two views and a residual above 0.15. Each trial uses a fresh simulated
capture. **10/10 hits, 0 wrong identities, 0/10 static false alarms**. Highest residual per trial
was 0.278 / 0.363 for moves and 0.066 / 0.079 for controls. Detection took **25.02 / 25.95 ms**
per three-view trial. These separated targets do not measure performance in clutter.

### E3 · Held-out photo check

Run the worker's build loop on the furnished room with unnamed mesh packets. Fit on the three
rig views and check on unseen phone poses at 1, 4 and 15 s. Each paired check scores
1 − mean absolute RGB error / 255 on the union of the two rendered silhouettes, using the
same surrounding ring to estimate exposed background. Average over visible views. Reject
missing evidence, a score below 0.6 or any decrease. No tolerance is applied to a decrease.

| Trial                     | Objects | Accepted | Rolled back | No view | Before        | Proposed      | Kept          | Regressions |
| ------------------------- | ------: | -------: | ----------: | ------: | ------------- | ------------- | ------------- | ----------: |
| Proxy → parts             |      29 |       27 |           1 |       1 | 0.762 / 0.810 | 0.894 / 0.977 | 0.894 / 0.977 |           0 |
| Corrupted texture control |      27 |        0 |          27 |       0 | 0.914 / 0.980 | 0.604 / 0.674 | 0.914 / 0.980 |           0 |

**Pass, zero regressions.** The invisible candidate contributes zero to all three distributions.
A rejected first proposal leaves no committed instance. A rejected update keeps the prior instance.
The negative control deliberately recolours all accepted parts magenta and recomputes the paired
baseline. Its comparison area differs from the proxy trial.

From in-memory input to proxy **231 / 232 ms**, to accepted write **307 / 433 ms**.
These timings exclude capture, network and database latency. The spec's 30 s–2 min proxy and
30 min–10 h refined-object targets remain unverified for real scans. The [model](images/live-reality/agent.jpg)
and [inspector](images/live-reality/agent-chair.jpg) show the separate loopback LiveKit run.
