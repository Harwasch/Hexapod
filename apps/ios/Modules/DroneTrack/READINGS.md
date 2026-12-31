# What the motion packet can tell us

Audit of the frozen tracker at 94e373211. The encoding comes from
[Observations](../DroneKit/Sources/DroneKit/Neo2/Observations.swift).
The noise assumptions are from [F's simulated receiver](../DroneKit/Sources/Simulated/Readings.swift)
at 7faac9177. They have not been measured on a Neo 2.

The wire quantizes ground velocity before rotating it into the body. Each
component of a zero code can conceal 0.05 m/s before bias. That is 7.07 cm/s
horizontally or 8.66 cm/s in 3D. The worst quantization error can remain
unchanged for a whole leg. The 2.89 cm/s per-axis RMS for uniform rounding
does not become independent at the next sample. Pressure height has the
same 5 cm half-bin. Attitude is encoded in tenths of degrees. The yaw
that rotates ground velocity and the yaw observation share the same error.

The receiver adds 5% gain uncertainty in rooms and up to 9% on grass,
2.5 cm/s slow offsets and 1.5 cm/s noise per axis, 2° yaw offset and
a slow 1.5° or 4° wave, up to 7 cm pressure bias and 2 cm noise. Including
rounding, one pressure reading can be 14 cm off. A change between two
readings can be 28 cm off before accounting for age. Packets can drop,
arrive late and reorder. The physical sample clock differs from receipt.

## Where the old tracker spent more precision than it had

The table lists the actual allowances in the frozen code. Sigma means one
standard deviation. A rejection gate is not an uncertainty estimate.

| Reader in DroneTrack                       | Dependence and allowance at 94e373211                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Tracker.begin, visual and Pad.solve        | Grounded required motors off, speed ≤0.10 m/s, height within 10 cm and visual pad agreement within 5 cm. Missing speed refused the launch picture. No rounding term. The pad fit charged the surveyed pad discrepancy and bound divided by three.                                                                                                                                                                                                               |
| Integral.start, advance and sigma          | One stationary speed sample set the bias. Pressure got 25% weight inside 15 cm. Relative yaw plus the surveyed launch rotation set every future heading. The stamped speed chord overrode the visual predictor. Sigma included 0.005 m/s bias times elapsed time, 3.5% of displacement, 0.0005 rad/√s yaw walk over path, 0.00009 m²/s white variance and a gap penalty. No sustained rounding or pressure term. A repeated zero could carry a stationary pose. |
| Motion.predict and Guide.advance           | Both packet endpoints set translation, yaw and gimbal set attitude. Height pulled the prior 14% inside 12 cm. A speed discontinuity could suppress the entire image. Guide uncertainty was 0.004 m/s times age plus 4% or 2.2% of distance. No separate yaw, pressure or quantization term.                                                                                                                                                                     |
| Motion calibration and heading slope       | Speeds below 0.04 m/s were treated as hover candidates, below one bin. Regression allowed 8.5% gain correction and 5 cm/s bias. Heading slope needed 32 fixed observations and 60 seconds. No initial drift estimate. A short leg could not calibrate this term.                                                                                                                                                                                                |
| Search, Pivot and Tracking.update          | A packet predicted search and could veto a good registration by disagreement. A speed below 0.18 m/s selected a turn hypothesis. No measurement precision is established by either cue. Pad, global, reflected and floor matches still test visual support.                                                                                                                                                                                                     |
| Flow, Chain.extend and Tracking.dt_track   | Epipolar agreement could retain the entire speed chord as position. The ray test checks direction and rotation. It cannot observe metric scale. The chain retained the capture floor and added 0.00012 m²/m plus 3% gain decaying towards 0.3% with calibrated travel. A stationary hypothesis incurred little growth. The greater floor could reach tens of metres without a fixed loop.                                                                       |
| Tracking body and Tracker.visual           | Pressure corrected the visual height 4% inside 10 cm. C++ mixed in 20% speed inside 0.6 m/s and smoothed the derivative. Swift fused the same packet again inside 0.5 m/s using a default 0.08 m/s sigma. This double counts evidence. Gimbal pitch is checked for an upright body. Its effect on an offset lens was not a separate covariance.                                                                                                                 |
| ExposureClock                              | Disjoint chord regression used 20 mm chord noise and an initial 110 ms sigma plus 25 ms jitter, with a 30 ms learned floor. A biased or quantized endpoint can resemble a timing shift. Until speed changes by 0.16 m/s the offset is unobservable.                                                                                                                                                                                                             |
| SpeedCheck                                 | Consecutive agreement reduced the sensor floor from 0.08 to 0.03 m/s sigma, plus 0.005 m/s bias and 2.6% gain. A 0.361 m/s unseen disturbance with 120 ms response was separately budgeted. Window agreement alone does not resolve a stuck code.                                                                                                                                                                                                               |
| Stereo.Window, Field and depth publication | The ordinary stereo baseline came from the same poses. Its shared relative term was 4.5% plus √2 times spin depth error, before endpoint and disparity terms. Ordinary stereo passed zero additional speed and yaw noise. Field used the caller's MotionNoise. A biased trajectory can give mutually consistent wrong depths.                                                                                                                                   |
| Navigation and GPS                         | Coasting requires explicit MotionNoise. Outdoor.swift supplied 0.03 m/s speed, 0.001 m/s bias, 0.5% gain, 0.035 m height, 0.006 rad heading and 0.0003 rad/√s walk. Those old test values cannot describe F's receiver. ReceiverRadius separately reserved the full receiver and tie error, age at the motion envelope and distance to the optical centre.                                                                                                      |
| HoverBridge                                | A packet below 0.1 m/s could propose a bridge. The bridge already paid half a bin on all axes plus 0.05 m/s bias, 2 m/s reachability and 160 ms skew. It only reports weak. No guard authority or map insertion.                                                                                                                                                                                                                                                |

## What a one-percent result means

[Qin, Li and Shen, VINS-Mono](https://arxiv.org/pdf/1708.03852)
report 0.88% end drift on a particular trajectory before loop correction.
That statistic is neither a per-picture radius nor a safety guarantee.
Their estimator couples tracked image features to preintegrated inertial
measurements, estimates bias and uses loop constraints. [Campos et al.,
ORB-SLAM3](https://arxiv.org/abs/2007.11898) also reuses older observations
across maps. These are research references only.

Without synchronized specific force and gyro increments there is no
independent metric acceleration constraint or fast rotation measurement.
A monocular image observes points through ratios of coordinates. Scaling
both a translated camera path and its newly learned points by the same
factor preserves all reprojections. A verified phone landmark, known
baseline, independent range or other surveyed reference fixes this gauge.
Pure rotation supplies no translation baseline.

At 5 m, for focal length 300 pixels and 0.5 m transverse travel, disparity
is 30 pixels. A one-pixel correspondence error alone costs 3.33% in range,
about 17 cm. One metre of travel doubles disparity. This helps the random
term but does not resolve shared scale. Even 1% drift costs 1 m in 100 m.
A persistent 1° heading error costs 1.05 m sideways in 60 m. A 5% common
scale error consumes 1 m in 20 m. A 5 cm/s hidden bias consumes it in 20 s.
These are separate examples before any three-sigma reserve. Lower altitude
or more overlap can preserve tracks. A proved sub-metre budget over a long
route requires observed metric references before it expires. Candidate
references are surveyed tags or additional georeferenced phone scans on
the route. A receiver whose own radius exceeds 1 m cannot certify this
limit alone.

## Simulated fault baseline before the visual rebuild

Run `bash apps/ios/Modules/DroneTrack/Benchmarks/readings.sh "$PWD/before"`
on ca38c6edd. The estimator is unchanged from 69b179876. Inputs are 15 s of
Home 1 optics, the 15 s straight passage on seed 101 and 36 s of the crossed
ranch survey on seed 1. Decode each picture once, retaining the original
loss mask where recorded. Use F's receiver with the physical motion samples
at 10 Hz. This is a prefix comparison, not a whole flight.

Each entry gives usable positions, median error and median radius in cm,
then the number outside. All attempts including radio drops count. No
doorway fix reached the new room.

| Receiver                    |          Home /150 |         Door /150 |           Ranch /360 |
| --------------------------- | -----------------: | ----------------: | -------------------: |
| F realistic                 | 138, 1.60/21.86, 0 | 66, 1.71/13.34, 0 |  330, 13.56/46.68, 0 |
| Speed missing               |  117, 1.44/9.54, 0 | 47, 1.31/11.42, 0 |    64, 1.98/12.12, 0 |
| Speed zero                  |  71, 1.45/10.11, 2 | 41, 1.80/11.17, 0 |    30, 2.62/15.20, 0 |
| 5% gain plus F bias         | 135, 7.87/38.92, 0 | 65, 1.71/13.22, 0 |   326, 8.89/47.66, 0 |
| Same plus 5° drift          | 134, 1.85/27.31, 0 | 65, 1.71/13.22, 0 | 315, 23.37/53.41, 26 |
| Reversed, scaled and biased |   2, 2.22/21.19, 0 | 27, 1.68/21.40, 0 |     1, 2.83/18.09, 0 |
| Gimbal only                 |  121, 1.44/9.57, 0 | 60, 1.69/12.10, 0 |    84, 2.17/12.11, 0 |

The two home misses were frames 29 and 30 with a worst ratio of 2.495.
The ranch drift run reached 1.033. Reversed speed exceeded the speed
bound on doorway pictures 38 and 39. On the ranch 21 depth views exceeded
the claimed RMS. The runner writes every miss to `misses.csv`.

For F realistic in the scanned home the 53 anchored hover fixes had
velocity errors 1.52/5.29/19.83 cm/s and radii 45.87/97.65/345 cm/s,
with ratios 0.030/0.110/0.203. The 29 anchored creep fixes through
0.30 m/s had errors 3.82/11.18/17.11 cm/s and radii
54.08/82.45/121.84 cm/s, ratios 0.066/0.160/0.394. Triples are
median/p95/maximum. Trace velocity is a centred finite difference. These
are observations on available fixes, not proof of instantaneous speed.
