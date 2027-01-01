# People in the live picture

**Harrison, should the drone fly only in rooms someone has personally checked and confirmed empty?**
I recommend yes. Keep the pilot outside the flight space, control every entrance and keep a clear view.
Check again at each launch, after any break in supervision and before adding another room.
“Scan it too” approves an outline. It says nothing about who is inside. If unsure, stay out.

The phone supplies a second chance to stop. **“Nobody seen” never means “nobody there.”**
No result can clear space, extend a deadline, prove a doorway safe or authorize movement.

## What the phone would do

Decode the live video once on the iPhone. Take colour frames before the tracker reduces them to greyscale.
Preserve the whole frame, orientation, exposure time and sequence number. Inspect ten fresh pictures a second.
Keep detection buffers in memory only. Disable preview uploads, remote photo questions, cloud sync and image logs
in this mode, even after an apparent negative. Keep only timings, fault codes and counts. Test offline.

1. Start with [Apple Vision revision 2](https://developer.apple.com/videos/play/wwdc2021/10040/).
   Use [VNDetectHumanRectanglesRequest](https://developer.apple.com/documentation/vision/vndetecthumanrectanglesrequest)
   with upper-body detection enabled. Compare full-body mode separately. Never require a face or skeleton.
2. Compare the [11.4 MB MediaPipe person detector](https://github.com/opencv/opencv_zoo/blob/main/models/person_detection_mediapipe/person_detection_mediapipe_2023mar.onnx)
   with [224 × 224 padded RGB input](https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/person_detection_mediapipe/mp_persondet.py).
   Run the detector each time using [ONNX Runtime for iOS with Core ML](https://onnxruntime.ai/docs/execution-providers/CoreML-ExecutionProvider.html).
   [OpenCV Zoo covers all files here](https://github.com/opencv/opencv_zoo/blob/main/models/person_detection_mediapipe/README.md)
   under [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0). Ship the licence, retain notices and mark changes.
   Include the [MIT runtime notice](https://github.com/microsoft/onnxruntime/blob/main/LICENSE). Pin weights, audit dependencies and exclude GPL/AGPL.

Compare each alone and both together. Pick thresholds on practice clips, then freeze them.
One hit anywhere from either enabled detector must trigger a stop in FlightGuard immediately.
Never wait for agreement, a second frame, a distance estimate or a network reply. Both can miss the same person. Never multiply their miss rates.

Cancel held commands and block automatic travel including return. Brake, stream neutral at 20 Hz, alert the pilot
and hover while safe. Keep [Stop, Land, mandatory landing and loss protections](PLAN.md) in force.
Never dodge, descend blindly or resume on a clear frame. Require a fresh human check and explicit restart.
An independent timer at the guard must stop motion on missing, frozen, stale, reordered or invalid video,
a hung detector, missed deadline or lost timing. Old results must never clear a stop. Prove command expiry on the aircraft too.

## What the published numbers measure

I found **no published rate of missed people** for either exact detector at a fixed alarm threshold in these conditions.
[Google's comparison](https://chuoling.github.io/mediapipe/solutions/pose.html) scores 17 joints on one person
2–4 m away. For yoga, dance and interval exercise, the shares of joints within tolerance (PCK@0.2) were
82.7%, 91.4%, 88.6% for Apple Vision pose and 90.2%, 92.5%, 93.5% for BlazePose Lite.
Those are different tasks. Subtracting from 100% cannot tell us how often a whole person vanished.
The [original BlazePose detector](https://arxiv.org/pdf/2006.10204#page=2) assumes a visible head.

For comparison, [Zhang et al., table 5](https://arxiv.org/pdf/1702.05693#page=7) report actual pedestrian miss rates
for Faster R-CNN trained on Caltech road scenes. On the original Caltech test labels, at 50% box overlap,
the detector missed 10.3% with up to 35% hidden and 68.3% with 35–80% hidden, for people at least 50 pixels tall.
These are [log averages over nine settings from 0.01 to 1 false positive per image](https://pdollar.github.io/files/papers/DollarPAMI12peds.pdf).
Neither figure predicts a phone alarm per encounter.

## What the lens misses

The [Neo 2 preview](../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift) has **uncalibrated**
centred focal lengths 0.55 and 0.98 in frame units. For a rectangular pinhole view, twice atan(0.5/f)
gives H = 84.5° and V = 54.1°. Level, that covers 23.5% of the horizon at once. In three dimensions
the fraction is asin(sin(H/2) × sin(V/2)) / π = **9.9%**. Turning changes which directions are blind.
[DJI's 119.8° lens specification](https://www.dji.com/uk/neo-2/specs?set_region=GB) gives no guaranteed live horizontal crop.
Measure the usable edges in each video mode with stabilisation, tilt and distortion before relying on any angle.

At 1.5 m camera height, level and 1 m away, the bottom edge is about 0.99 m above the floor.
A small child or someone lying down can be entirely below it. From above, shoulders may hide the body.
Test sitting, crawling, lying, a head behind furniture, only legs or a reaching arm and two people crossing.
Dark clothes, dim rooms, bright windows behind someone, motion blur and video breakup can erase detail.
Mirrors, portraits, posters and TVs can trip a stop. Never suppress a region because it once showed a screen.

## From first visibility to hover

Proposed limits for a successful first look, all unproved on hardware. Allow 100 ms until exposure,
85 ms for transmission and decode, 40 ms for the queue, preparation and all enabled detectors together,
then at most 50 ms to the next guard tick. Alarm by **225 ms**, stop command by **275 ms**.
At 10 pictures/s that gives detection 400 ms of elapsed work per second. A missed person has no bounded delay.

Extend G's `~/.cache/drone-scan/out/g/speed.md` table. Keep its full 0.50 s reaction allowance
(0.35 + 0.15 picture age) even where delays overlap. Increase reaction T to 0.775 s throughout.
For speed v in m/s, brake time B = v/1.2, travel S = vT + v²/2.4, uncertainty U = 0.126 + 0.0675 + 0.69(T+B).
Centre stop R = hypot(0.14,0.14) + 0.08 + U + S × (1 + sin(0.15 + 0.1T)), angle in radians.
Keep range age d = 0.50 s separately. Person gap from the last range = R + vd + 1.4(d+T+B).
Add 1 m for someone appearing in front of the wall. Compare strictly against wall distance after range error.

| Speed m/s | Entry to rest T+B s | Person gap m | G wall m | Revised wall m |
| --------: | ------------------: | -----------: | -------: | -------------: |
|       0.0 |               0.775 |        2.791 |    3.216 |          3.791 |
|       0.1 |               0.858 |        3.115 |    3.506 |          4.115 |
|       0.2 |               0.942 |        3.450 |    3.805 |          4.450 |
|       0.3 |               1.025 |        3.795 |    4.114 |          4.795 |
|       0.4 |               1.108 |        4.150 |    4.433 |          5.150 |
|       0.5 |               1.192 |        4.515 |    4.762 |          5.515 |
|       0.6 |               1.275 |        4.890 |    5.101 |          5.890 |
|       0.7 |               1.358 |        5.275 |    5.450 |          6.275 |
|       0.8 |               1.442 |        5.671 |    5.809 |          6.671 |
|       0.9 |               1.525 |        6.077 |    6.178 |          7.077 |
|       1.0 |               1.608 |        6.493 |    6.557 |          7.493 |

Rows above the [0.5 m/s indoor cap](PLAN.md) are comparisons only. Zero shows the reserve at rest.
Assume level head-on motion, wind 0.45 m/s and approach at 1.4 m/s. Use unrounded values.
Never extend range deadlines. At 0.5 m/s even a fresh 4 m wall fails. If any required bound or direction lacks evidence, withhold movement.

[DroneTrack's desktop replays](../../apps/ios/Modules/DroneTrack/README.md) reached 43.62 ms per picture.
Phone cost is unknown. On the oldest supported iPhone compare tracking alone, each detector and both,
with decode, map, controls and onboard recording active for three consecutive batteries, cold and hot, including low power.
Measure queue age, dropped pictures, processor and memory use, battery drain, heat, tracker delay, lock and error,
and guard tick gaps. Run tracking and detection off the control thread. Keep one frame in progress per detector.
Discard backlog and stop on overruns. Prove the 100 ms frame interval and 50 ms guard interval under load.

## Evidence before a first flight

- [Open Images V7](https://storage.googleapis.com/openimages/web/factsfigures_v7.html) offers stills with occlusion and depiction labels.
  Labels are CC BY 4.0. Verify each photo's listed CC BY 2.0 individually.
  [COCO](https://cocodataset.org/dataset/termsofuse.htm) annotations are CC BY 4.0. Check Flickr terms and each image's rights separately.
- [Aerial parking scenes](https://zenodo.org/records/21216709) at 40–60 m and [MOBDrone](https://zenodo.org/records/5996890)
  over water at 10–60 m offer overhead stress tests under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  Credit creators, link source and licence, record changes and check privacy rights. Exclude unclear rights and
  [Stanford Drone](https://cvgl.stanford.edu/projects/uav_data/) (CC BY-NC-SA 3.0) from product work without permission.
  Public images cannot establish our entry timing or count toward the flight gate.
- Film our camera on a secured stand or moving rig with propellers removed and motors disconnected.
  Use consenting adults, marked distances, measured light, synchronised reference video and a visible clock.
  Use child-sized dummies for staging. For real child coverage require separate consent, guardian permission,
  assent and a supervised camera-only session. Leave that claim open if unavailable. Keep footage encrypted,
  access limited, deletion scheduled and all real pictures out of git. Use a dummy and an empty netted enclosure for braking.
- Two reviewers independently mark first visible pixels through disappearance, resolve disagreements and
  count one appearance per person, including brief glimpses between samples. Keep people, rooms and sessions
  separate across tuning and final trials. Count blind approaches separately. Never count frames as trials.
- Count a miss if no matching person alarm arrives by 225 ms or the earlier required stop deadline.
  Record late, never seen and fault-only stops separately. Report misses per 1,000 with raw counts by distance
  (<1, 1–3, >3 m), visible height at detector input (<32, 32–95, ≥96 pixels), pose, angle, age group, cover,
  light and blur. Give median, 95th, 99th and worst entry-to-alarm, command and measured rest times.
  Check matches against marked people so a TV alarm cannot hide a missed child. Time rest by external motion tracking.
  Count false stop episodes per empty flight-hour, including screens and reflections. Report fault stops separately.

**Proposed gate, currently unpassed.** Freeze hardware, software, thresholds and trial mix first.
For n independent appearances with miss probability 0.001, the chance of zero misses is (1 − 0.001)ⁿ.
Require 0.999ⁿ ≤ 0.05, so n ≥ ln(0.05)/ln(0.999) ≈ 2,994.23. With **zero misses in 2,995**,
the one-sided 95% upper bound is 1 − 0.05^(1/2995) ≈ 0.99974 per 1,000. Count correlated takes as one trial.
That bound covers only the sampled mix. Require separate evidence for each claimed group.
For ten simultaneous claims use 0.05/10 per group, hence 5,296 independent appearances each with zero misses.

Before a first flight require the overall gate, zero late or missed visible cases, physical exclusion on blind approaches,
zero false alarms in 30 hours of empty-room replay, no timing or tracking regressions under load and every
injected fault stopping on time. A failure blocks release. Fix it and use fresh held-out trials.
Make the first powered check under supervision in an empty netted test space with guards, a dummy and independent stop.
Verify actual braking and hover against every bound, then repeat the false-alarm check over 30 empty flight-hours.
Keep autonomous use locked pending [BENCH](BENCH.md), verified separation and all these checks.

**Blind sides, obstructions, rapid or close entries and people between frames remain unprotected.**
The camera or phone can fail and the drone can drift. Someone can walk straight into spinning rotors after a perfect stop.
If access cannot be controlled, do not fly.
