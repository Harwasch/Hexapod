# Camera estimates for moved objects

[ADR 0025](DECISIONS/0025-live-object-poses.md) defines the object and event
formats. **Keep this feature off.** The noisy evaluation below missed both the move and false-move gates. It requires a committed agent model,
a measured or fitted floor and the [people detector](live-people.md).

Set `LIVE_MOVED` on the API. The values are `off`, `owner` (founder places)
and `on` (places with a known owner). Other values disable the feature.
The place also needs owner consent and must pass the API's `LIVE_PEOPLE`
scope. The uncached sensor roster supplies `X-Live-Moved`, and on a grant
supplies `X-Live-Moved-Model` and `X-Live-Moved-Consent`. The change worker
needs both positive grants and both positive version numbers. A missing
model, revoked grant or failed refresh drops its comparison buffers.
There is no worker switch, separate model download or schema migration.

Select a modeled object in Simulator to see its age on the scene clock.
An uncertain estimate stays put with an old label. The Events list links
to the observation time. A new owner edit or rebuilt element retires the
estimate. New observations start from the new baseline. Turning the agent
off retires live rows without purging history. The raw scan stays as captured.

## Measurement

The worker compares only clear views from the same fixed registration. It
keeps a recent background, first clear arrival and settled sample in memory.
The occupied source provides colors. Pixels newly occupied in the settled
view must previously have been empty of that object. The projected compound
must also lose occupancy at the source. A repeated clear view can confirm
an unchanged pose. The solver fits part silhouettes over X, Z and yaw at
the original floor contact height, compensating for lens distortion. It
abstains on clipped, symmetric, ambiguous or poorly matched silhouettes.

Run in `tools/live` with the existing Nano cache and web dependencies installed.

- `uv run python -m sim.moved` renders development seats and benches.
  All 20 correct center/key matches gave a single smoothed confidence
  estimate of 21/22 with a uniform prior. This is preliminary simulation
  calibration. The largest development center and absolute wrapped angle
  errors were 0.81 cm and 0.62°. Motion needs more than 3.5 cm or 0.10 rad.
- `uv run python -m sim.moved_holdout` runs the original evaluation. The split
  uses different room dimensions, camera poses, intrinsics, object sizes,
  colors and poses from development. It uses the same procedural families.
  Four trials turn in place, four translate 13 cm, and twelve combine motion
  and rotation. There is a stationary shelf candidate. Each trial starts
  with warm CPU detection credit and one 640 × 360 camera sampled at 2 Hz.
  A local pipe delivers serialized worker deltas to the web scene store
  with fixture revision metadata. Latency includes the settling window and
  processing through store receipt. It excludes video transport, database,
  production room latency and screen rendering.

The original clean-image run scored **20/20** within 5 s and 5.08 cm with zero abstentions.
Median / maximum latency was 1.204 / 1.219 s, center error 0.30 / 0.80 cm
and absolute wrapped yaw error 0.23 / 0.72°. The same inputs without objects
produced zero object operations. One simulated day produced zero false moves
with 24 upserts. That day samples 12 seconds per hour at 2 Hz, alternating
people traffic, occlusion, exposure changes and model rebuilds. Quiet gaps
advance the scene clock without inference.

## Noisy held-out video

Evaluation frozen in `616343f1a`, with the original solver and thresholds.
Run `uv run python -m sim.moved_stress smoke` on development inputs only.
The two held-out commands are `uv run python -m sim.moved_stress moves` and
`uv run python -m sim.moved_stress day`. Use Linux with the cached Nano
weights and web dependencies. The runner keeps one clip at a time in memory.
Seeds start at 32000 for development, 940000 for moves and 980000 for the day.

Each 640 × 360 clip has 12 s before settling and 20 s after. During the last
2 s of travel the renderer integrates two positions across a 1/30 s shutter.
Each frame gets independent vibration up to one pixel per axis, slow exposure
and white-balance shifts, Poisson shot noise and Gaussian read noise. Night
uses lower-contrast gray with illumination hot spots. A single-threaded
libx264 encoder and decoder round-trip 4:2:0 video at 10 Hz with a 448 kbit/s
target. These are simulated stream settings. There was no calibration against
a particular Tapo camera.

Nineteen clips contain 20 moves, including two simultaneous keys. Two more
clips test below-jitter motion separately. A wrong or early first move cannot
be repaired by a later report. The deadline starts when travel ends, even
while a person remains in the room. Lost registration spans 3 s either side
of settling and returns with a new calibration version. A safe abstention
still counts as a miss. A plain-scan replay gets the same decoded inputs at
the 2 Hz trigger limit with no agent objects.

Each mode receives identical decoded clips in real time through the production
receiver, change trigger, CPU Nano detector and object worker. A local revision
fixture sends serialized deltas to the web scene store and waits for the
matching object and version to appear. Time includes scheduling, detector
work, settling, fitting and delivery through that store. It excludes video
transport, decoding, the real API, room network and screen draw.

Burst starts with five CPU seconds of detector credit. Sustained starts with
0.29 CPU seconds of debt. Both use the production refill of 0.08 CPU seconds
per second. A Linux controller stops and resumes the sustained worker at
roughly 20 ms of aggregate CPU per 80 ms, including both inference threads.
The viewer runs outside that limit. This emulates the shared baseline described
in [live people](live-people.md#cpu-measurements). Scheduling varies by host.

### Move results

The original evaluation reused two clean images per clip. It measured a warm
burst with scripted scene times. The harder evaluation processed 6,720 distinct
frames at an achieved 453.4 kbit/s, then replayed both CPU modes. Reported
errors and times below are median / maximum over **received targets only**,
including late reports. The first row counts every target, including misses.

| Metric                                            |      Original |    Noisy burst | Noisy sustained |
| ------------------------------------------------- | ------------: | -------------: | --------------: |
| Correct key within 5 s and 5.08 cm, minimum 18/20 |         20/20 |      **12/20** |        **0/20** |
| Abstentions                                       |             0 |              7 |              15 |
| Late reports                                      |             0 |              1 |               5 |
| Receipt after settling (s)                        | 1.204 / 1.219 | 1.473 / 11.851 |  6.834 / 21.017 |
| Center error (cm)                                 | 0.298 / 0.804 |  1.432 / 2.767 |   0.943 / 2.465 |
| Absolute wrapped yaw error (°)                    | 0.234 / 0.719 |  0.766 / 3.380 |   0.412 / 0.917 |
| Below-jitter false moves                          |      untested |            0/2 |             0/2 |

Plain scans produced zero object operations in both the original and noisy
tests. The noisy control replay sampled 1,092 frames across all 21 clips.
Neither CPU mode made extra move claims. Nano ran 184 times in burst and 85
times under the sustained cap. The observation window allows an already
running inference to finish, hence one receipt beyond 20 seconds.

| Scenario                                          | Targets | Burst on time | Sustained on time |
| ------------------------------------------------- | ------: | ------------: | ----------------: |
| Daylight turns only, including a near-square seat |       3 |             3 |                 0 |
| Translations of 46, 51 and 58 mm                  |       3 |             3 |                 0 |
| Near-square translations with rotation            |       2 |             2 |                 0 |
| Partially outside the frame                       |       2 |             0 |                 0 |
| Person partly occludes the object and leaves      |       2 |             2 |                 0 |
| Person sits down on the moved chair               |       1 |             0 |                 0 |
| Camera reports Not sure                           |       1 |             0 |                 0 |
| IR including one turn in place                    |       3 |             0 |                 0 |
| Carry with a departing person                     |       1 |             1 |                 0 |
| Two objects moved at once                         |       2 |             1 |                 0 |

In burst the two partial occlusions took 3.548 and 4.470 seconds. The seated
case took 11.851 seconds. Neither mode reported a move while registration
was lost or identified both simultaneous moves. Neither reported any of the
IR or clipped targets. In sustained mode only the three daylight turns, one
51 mm translation and one paired object reached the viewer, all late.
Both below-jitter controls (15 mm and 30 mm with a 0.05 rad turn on the
second) stayed below the original reporting thresholds.

### False moves over a scene day

The original 24 short windows covered 576 frames. The second split walks
all 172,800 half-second slots on one scene clock. Independently scheduled
events overlap. Background lights switch, sun crosses the floor, TV images
flicker and a curtain moves. The worker samples at 2 Hz during disturbances,
wake tails, active tracks, pending comparisons and detector debt. Quiet
intervals keep a fresh sample at least every 20 s and preserve refresh and
day/night boundaries. Skipped slots advance the clock without new pixels
or detection. The replay uses the normal trigger, Nano and CPU credit
accounting, charging measured inference CPU and refilling by scene time.
It runs faster than wall time without the separate process cap. H.264
prediction spans successive retained frames. Quiet gaps therefore cannot
measure every possible noise wake or codec transition.

| Day metric                | Original | Noisy day |
| ------------------------- | -------: | --------: |
| False moves, maximum 1    |        0 |    **56** |
| Frames processed          |      576 |    23,149 |
| Half-second slots omitted |  172,224 |   149,651 |
| Object upserts            |       24 |     1,598 |

All 56 false moves concerned the same stationary seat. The shelf had no
false moves. Each moved upsert counts once, without merging repeated claims
into one incident. The other upserts were 753 observed and 789 unsure.
Nano ran 11,788 times, with detections on 3,387 passes. The day included
4,342 IR frames, 366 walks at intervals of two to six minutes, 79 pet crossings,
56 curtain movements, 72 TV bursts, 20 light switches and five model rebuilds.

### Decision

Keep `LIVE_MOVED` off. The original 20/20 and the development confidence
estimate substantially overstate performance on these harder cases. The
center errors cover only claims that reached the viewer. They say nothing
about missed moves or false reports in a stationary room. No solver or
threshold changes were made and the new split was run once.

The room, furniture and people are procedural. Real cameras still need
validation for texture, similar furniture, reflections, occlusion, IR
switching, drift, video quality, detector misses, sustained load and
end-to-end delivery. A displaced object at cold start may lack a usable
before view. A long occupancy can prevent comparison altogether.
