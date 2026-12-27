# Camera estimates for moved objects

[ADR 0025](DECISIONS/0025-live-object-poses.md) defines the object and event
formats. **Parked. Keep `LIVE_MOVED` off.** Round two passed the false-move
and plain-scan gates but missed the 18/20 requirement in both CPU modes.
The feature requires a committed agent model,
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

## Round one (now development data)

Evaluation frozen in `616343f1a`, with the original solver and thresholds.
Run `uv run python -m sim.moved_stress smoke` on development inputs only.
The two original replay commands are `uv run python -m sim.moved_stress moves` and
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

## Round two

The first noisy split, including its full day, became development data.
The changes below were made before freezing `70dd305ec`. The new evaluation
used `uv run python -m sim.moved_stress moves2` and
`uv run python -m sim.moved_stress day2` once each. No tuning followed.
The release gates and CPU limits stayed fixed.

### Why the stationary seat moved

The worker compared the new color mask against two slightly different
outlines. It measured gains against the earlier segmented image and losses
against the projected model. Blur, white balance and opposite camera shifts
can change many pixels along the perimeter while leaving the interior still.
A fit initialized from the changed bounding rectangle can then shift far
enough in depth to cross the 3.5 cm jitter limit.

With the first day's seat fixed, two opposite one-pixel camera shifts and
a Gaussian blur gave a **3.61 cm false translation** at 0.947 silhouette
overlap. This happened without a person, previous live pose or rebuild.
A separate development probe held the seat and lights fixed, sampled 60
noisy, compressed frames five seconds apart and compared each to up to five
following frames. Two of 285 comparisons gave a 4.06 cm false move before
the fix, zero after. In the first day, 40 of the 56 reports had no scheduled
disturbance in the preceding four seconds. The replay kept no images, so
the exact cause of every historical report cannot be established.

The solver now requires at least 3% of the projected area on **each** side
of the exchange beyond a two-pixel edge band. The destination must be
outside both earlier outlines. The vacancy check uses the whole current
mask so a second similar object appearing elsewhere cannot erase the
original. Color frames get per-channel exposure and white-balance correction
and the winning projection gets a joint horizontal refinement.

Gray frames use a spatial change trigger for low contrast and opposite
brightness changes at departure and arrival, with a noise-dependent
threshold. Both clear views must fit independently at 0.90 overlap or
better and agree within the original position and turn jitter. Switching
between color and monochrome invalidates the comparison. One development
turn merged into the wall and still produced no report.

A detector-clear source can become the initial baseline after a quiet
second without another inference. A clear arrival with no active track
can skip the redundant intermediate check while the trigger stays quiet.
An object report still requires independent clear arrival and settling
samples in addition to the baseline. The shared credit, 2 Hz maximum,
camera fairness and worker size are unchanged.

### Frozen evaluation

Seeds start at 1640000 for moves and 1780000 for the day. Room dimensions,
cameras and furniture were resampled. The new layout adds a wall, moves and
resizes the shelf and braces the rear legs of the furniture. People and
pets arrive more frequently at mealtimes and less often at night. The
stream model, two CPU modes, move kinds, per-key scoring, two below-jitter
controls, plain-scan replay and event-driven sampling follow round one.
The two rounds use different inputs, so their difference is not a paired
estimate of the effect of the fixes.

The new clips contained 6,720 frames at 453.6 kbit/s. Times and errors
are median / maximum over received targets only. Abstentions count as
misses in the first row. Reports after 20 s came from in-flight work.

| Metric                                            |       R1 burst |       R2 burst |   R1 sustained |    R2 sustained |
| ------------------------------------------------- | -------------: | -------------: | -------------: | --------------: |
| Correct key within 5 s and 5.08 cm, minimum 18/20 |          12/20 |      **11/20** |           0/20 |        **0/20** |
| Abstentions                                       |              7 |              8 |             15 |               8 |
| Late reports                                      |              1 |              1 |              5 |              12 |
| Early reports                                     |              0 |              0 |              0 |               0 |
| Received centers beyond 5.08 cm                   |              0 |              0 |              0 |               0 |
| Receipt after settling (s)                        | 1.473 / 11.851 | 1.707 / 10.860 | 6.834 / 21.017 | 12.557 / 21.600 |
| Center error (cm)                                 |  1.432 / 2.767 |  1.193 / 2.902 |  0.943 / 2.465 |   1.740 / 3.197 |
| Absolute wrapped yaw error (°)                    |  0.766 / 3.380 |  0.832 / 5.420 |  0.412 / 0.917 |   0.517 / 1.255 |
| Below-jitter false moves                          |            0/2 |            0/2 |            0/2 |             0/2 |
| Nano passes                                       |            184 |            143 |             85 |              70 |

In round two, burst recognized one of three IR moves in 1.371 s, with
2.70 cm center error and 5.42° wrapped yaw error. Round one recognized none.
Burst missed the IR turn, one IR translation, the 51 mm translation, both
clipped targets, the move during lost registration and both simultaneous
targets. The seated case arrived late at 10.860 s. Under the cap, the
two temporary occlusions arrived at 19.177 and 19.064 s. Neither mode
made extra claims. The separate plain-scan replay produced zero operations
in 1,092 samples in each round.

### False moves and controls

| Gate or sampling count                   | Round one | Round two |
| ---------------------------------------- | --------: | --------: |
| False moves per simulated day, maximum 1 |        56 |     **0** |
| Plain-scan object claims, required 0     |         0 |     **0** |
| Frames processed                         |    23,149 |    17,774 |
| Quiet half-second slots omitted          |   149,651 |   155,026 |
| Nano passes                              |    11,788 |     9,313 |
| Passes with detections                   |     3,387 |     2,757 |
| Object upserts                           |     1,598 |       333 |

The second day covered 402 walks, 89 pet crossings, 50 curtain movements,
70 TV bursts, 20 light switches and six model rebuilds. Of the retained
frames, 4,534 were IR. The worker emitted 167 observed and 166 unsure
upserts. Both days used the same 20 s maximum gap between retained samples
during quiet periods. The new scene and the worker's different wake and
settling behavior both affect the number of frames processed. Zero false
moves on one sampled day cannot establish a real-camera daily rate.

### CPU estimate for one busy camera

The worker measured process CPU and elapsed wall time around every Nano
call on the new clips. The two-thread model, 0.08 CPU second per second
refill and 20 ms per 80 ms aggregate sustained cap were unchanged.

| Seconds per pass      | Median CPU | p95 CPU | Median wall | p95 wall |
| --------------------- | ---------: | ------: | ----------: | -------: |
| Burst (143 passes)    |      0.333 |   0.344 |       0.171 |    0.177 |
| Sustained (70 passes) |      0.716 |   0.724 |       2.375 |    2.500 |

At the sustained p95 cost the detector needs about 9.05 s to earn another
pass (0.724 / 0.08). The two clear checks alone would consume 1.448 CPU
seconds, more than the entire machine's 1.25 CPU seconds in five seconds
at baseline. They also take about five wall seconds before fitting or
any wait for a person. The process stop/resume approximation adds overhead.
These measurements should not be treated as a Fly benchmark.

For a clear room, two checks every five seconds imply a detector-only
floor of 0.14 to 0.29 cores using the two measured p95 costs. That average
leaves no allowance for prior debt or sampling a person in motion. To keep
up with a continuously changing 2 Hz input, the corresponding estimate
is 0.69 to 1.45 cores (two times the p95 CPU seconds per pass).
A sizing trial could start at **one sustained core per busy camera with
about 0.7 CPU second per second of detector credit** if burst efficiency
holds, or about **two cores and 1.45 credit per second** at the measured
throttled cost. The remaining capacity must also cover fitting, decoding
and registration. Raising machine capacity alone leaves the current
software credit limit in place. No resource settings were changed.
Even unlimited CPU cannot guarantee the gate when a person stays longer
than five seconds, registration is lost or evidence is ambiguous.

### Decision

**Parked with `LIVE_MOVED` off.** Burst reached 11/20 and sustained reached
0/20 against the required 18/20. More CPU alone cannot recover the burst
misses. The original 20/20 and the development confidence
estimate substantially overstate performance on these harder cases. The
center errors cover only claims that reached the viewer. They say nothing
about missed moves or false reports in a stationary room. The second split was run once with the revised solver frozen.

The room, furniture and people are procedural. Real cameras still need
validation for texture, similar furniture, reflections, occlusion, IR
switching, drift, video quality, detector misses, sustained load and
end-to-end delivery. A displaced object at cold start may lack a usable
before view. A long occupancy can prevent comparison altogether.
