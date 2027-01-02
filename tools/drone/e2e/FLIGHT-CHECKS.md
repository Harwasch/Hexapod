# Simulated flight checks

Harness bf1698ccb, guard 81e0b7f2a, tracker ea9853aa5, explorer f66b93ba7,
simulator f302b3e0a and landing check 829b2b1cb. Home number equals seed.
The planning, proof and dry checks use the legacy pictures to preserve
the original draught comparison. Door smoke uses the current pictures.

## Planner delivery · guard 81e0b7f2a

Homes 1 and 4 ran for 30 s and home 3 for 110 s. Factor 0
preserves immediate delivery. Factors 1, 2 and 4 multiply observed wall
time by a guessed phone ratio. A positive delay costs at least one 50 ms
tick. Superseded means a new picture arrived or the original observation
was no longer usable. The app waits up to 200 ms. Our harness keeps
tracking even during that window and conservatively drops movement
on a replaced picture. See [the timing protocol](README.md).

The slow answer was planted on the first flying request. At 100 ms,
home 1 had a newer picture and home 4 still had the same fix. At 500,
2,000 and 10,000 ms both homes discarded the answer at 200 ms. All
eight held hover requests until completion, then asked again. None of the eight
reported a stale tick or acted on an expired answer. Replaying
the factor 2 schedule reproduced 602 and 601 complete tick records.
The injected delays affect the virtual schedule. The timing table measures
host wall time.

In the 12 unplanted, non-replay flights, 6,293 answers had a median of
0.059 ms, nearest-rank p99 of 2.186 ms and maximum of 10.707 ms. Even
at 4× the slowest answer was under one tick. The three charged settings
therefore produced identical ticks on each seed. No answer reached the
deadline naturally. There were 738 superseded answers on those paths.

At home 3 the guard reported stale on 36 immediate-delivery ticks and
112 at each charged factor. Five and one of those ticks respectively
had the landing flag set. None sent a land command. All four runs were
still flying at the limit. No planning run earned a two-view score.
These traces exercise delivery but do not measure useful room coverage
or the phone's timing.

### Outcomes

Stick ticks count any nonzero axis including yaw. An airborne finish
at the time limit gives no information about the landing.

**Simulated DroneTracker · position easier than real**

| Factor or plant ms | Seed | Room 3D / coarse / close | Home 3D / coarse / close | Stick ticks | Drift m | Contact | Final state |
|---|---|---|---|---|---|---|---|
| 0 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 14/601 | 0.139 | none | flying · explorer |
| 0 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/601 | 0.085 | none | flying · explorer |
| 0 | 3 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 379/2202 | 0.048 | none | flying · explorer |
| 1 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/602 | 0.079 | none | flying · explorer |
| 1 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 12/601 | 0.129 | none | flying · explorer |
| 1 | 3 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 335/2202 | 0.198 | none | flying · explorer |
| 2 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/602 | 0.079 | none | flying · explorer |
| 2 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 12/601 | 0.129 | none | flying · explorer |
| 2 | 3 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 335/2202 | 0.198 | none | flying · explorer |
| 4 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/602 | 0.079 | none | flying · explorer |
| 4 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 12/601 | 0.129 | none | flying · explorer |
| 4 | 3 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 335/2202 | 0.198 | none | flying · explorer |
| plant-100 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 14/601 | 0.139 | none | flying · explorer |
| plant-100 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/601 | 0.085 | none | flying · explorer |
| plant-500 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 14/601 | 0.139 | none | flying · explorer |
| plant-500 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/601 | 0.085 | none | flying · explorer |
| plant-2000 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 14/601 | 0.139 | none | flying · explorer |
| plant-2000 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/601 | 0.085 | none | flying · explorer |
| plant-10000 | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 14/601 | 0.139 | none | flying · explorer |
| plant-10000 | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/601 | 0.085 | none | flying · explorer |
| replay | 1 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 8/602 | 0.079 | none | flying · explorer |
| replay | 4 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 12/601 | 0.129 | none | flying · explorer |

### Every measured answer

**Simulated DroneTracker · position easier than real**

Planner wall time in ms. Phone factor is a guess. P99 uses nearest rank.

**Simulated DroneTracker · position easier than real**

| Flight | Answers | Median | P99 | Worst | Factor | Late | Superseded |
|---|---:|---:|---:|---:|---:|---:|---:|
| pilot/0/homes-1 | 265 | 0.051 | 0.509 | 0.666 | 0 | 0 | 0 |
| pilot/0/homes-4 | 260 | 0.061 | 0.507 | 0.845 | 0 | 0 | 0 |
| longer/0/homes-3 | 1046 | 0.042 | 3.438 | 10.707 | 0 | 0 | 0 |
| pilot/1/homes-1 | 265 | 0.049 | 0.656 | 0.673 | 1 | 0 | 43 |
| pilot/1/homes-4 | 260 | 0.058 | 0.709 | 1.266 | 1 | 0 | 39 |
| longer/1/homes-3 | 1049 | 0.134 | 2.807 | 9.640 | 1 | 0 | 164 |
| pilot/2/homes-1 | 265 | 0.047 | 0.541 | 0.729 | 2 | 0 | 43 |
| pilot/2/homes-4 | 260 | 0.058 | 0.775 | 0.941 | 2 | 0 | 39 |
| longer/2/homes-3 | 1049 | 0.133 | 2.434 | 9.738 | 2 | 0 | 164 |
| pilot/4/homes-1 | 265 | 0.051 | 0.545 | 0.786 | 4 | 0 | 43 |
| pilot/4/homes-4 | 260 | 0.061 | 0.873 | 1.826 | 4 | 0 | 39 |
| longer/4/homes-3 | 1049 | 0.134 | 2.991 | 9.692 | 4 | 0 | 164 |
| pilot/plant-100/homes-1 | 265 | 0.051 | 0.642 | 0.779 | 0 | 0 | 1 |
| pilot/plant-100/homes-4 | 260 | 0.062 | 0.488 | 0.902 | 0 | 0 | 0 |
| pilot/plant-500/homes-1 | 261 | 0.051 | 0.607 | 0.809 | 0 | 1 | 0 |
| pilot/plant-500/homes-4 | 256 | 0.061 | 0.585 | 0.861 | 0 | 1 | 0 |
| pilot/plant-2000/homes-1 | 246 | 0.051 | 0.626 | 0.830 | 0 | 1 | 0 |
| pilot/plant-2000/homes-4 | 242 | 0.058 | 0.579 | 1.264 | 0 | 1 | 0 |
| pilot/plant-10000/homes-1 | 166 | 0.048 | 0.581 | 0.693 | 0 | 1 | 0 |
| pilot/plant-10000/homes-4 | 165 | 0.059 | 0.564 | 0.975 | 0 | 1 | 0 |
| pilot/replay/homes-1 | 265 | 0.051 | 0.484 | 0.947 | 2 | 0 | 43 |
| pilot/replay/homes-4 | 260 | 0.057 | 0.866 | 1.269 | 2 | 0 | 39 |
| Overall | 8679 | 0.057 | 1.183 | 10.707 | — | 6 | 821 |

## Independent proof ceiling · guard 81e0b7f2a

This separate treatment supplies true independent poses with 10 cm stated
horizontal and vertical limits. Confirmed counts distinct witness times
from the live guard. Only the every-picture case remained airborne at
the 30 s limit. The other three landed after a blocked decision. An offer
does not guarantee that enough separate views agree.

### UPPER LIMIT · guard 81e0b7f2a · homes:1 · 6 cm/s after hover

| UPPER LIMIT · proof interval s | Offered | Confirmed | Room 3D / coarse / close | Home 3D / coarse / close | Contact |
|---|---|---|---|---|---|
| each picture | 298 | 10 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | none |
| 4 | 6 | 0 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | none |
| 8 | 3 | 0 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | none |
| 16 | 2 | 0 | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | none |

## Archive check · guard 81e0b7f2a

**Simulated DroneTracker · position easier than real**

Dry indices 0, 5, 28, 62 and 124 all matched 809f7fc8e exactly on the
unrounded outcome fields. Resuming reused the five samples. The landing
contacts were all at 45 cm/s, including climb / no gust / real / seed 1,
climb / gust / map,pose / seed 1 and hover / gust / real / seed 1.
The selected cases cannot estimate a contact rate.

Case 5 demanded landing at 8.05 s. The recorded blind charge was
0.21537 m, place limit zero, position error allowance 0.09347 m,
accepted climb gap 0.12062 m, proved drift 0.11265 m/s towards +X
and horizontal hull radius 0.19799 m. These quantities are not all
additive. See [the comparison command](SENSITIVITY.md).


## Door opening smoke · guard 533e4627a

The initial build omitted the simulated climb duration and never launched
on either seed. The rerun uses harness e495245ec, taking 2.3 s from the
selected guard revision's simulated profile. Unexercised requests give
no evidence about a draught during that manoeuvre.

### Door wind · guard 533e4627a

**Simulated DroneTracker · position easier than real**

Linear rise times are guesses. The last number is both plan and seed.

| Phase-cm/s-rise s-seed | Onset s | Room 3D / coarse / close | Home 3D / coarse / close | Contact | Drift m |
|---|---|---|---|---|---|
| climb-6-0-1 | unexercised | — | — | — | — |
| hover-9-0.5-4 | unexercised | — | — | — | — |
| step20-12-2-1 | unexercised | — | — | — | — |
| landing-12-0-4 | unexercised | — | — | — | — |

Harness 5a9b0ef84 repeated the same smoke inputs with guard 8e479a543.
Both guards refused launch on both seeds after correcting the profile.
Each seed 1 case had 182 blocked ticks and each seed 4 case had 181,
with harness diagnostics “outside envelope” and “brake outside envelope”.
No aircraft left the ground. These diagnoses do not identify the exact
failed map cell. The door opening could not have caused the refusals
because it had not yet triggered.

Two independent Swift tests fed synthetic states to the onset checks.
All eight manoeuvres triggered on their intended tick. Requests without
the required motion did not trigger. All three speeds and all three rises
gave the expected initial, halfway and sustained wind rates. The tests
do not establish the response of an airborne vehicle.

### Door wind · guard 8e479a543

**Simulated DroneTracker · position easier than real**

Linear rise times are guesses. The last number is both plan and seed.

| Phase-cm/s-rise s-seed | Onset s | Room 3D / coarse / close | Home 3D / coarse / close | Contact | Drift m |
|---|---|---|---|---|---|
| climb-6-0-1 | unexercised | — | — | — | — |
| hover-9-0.5-4 | unexercised | — | — | — | — |
| step20-12-2-1 | unexercised | — | — | — | — |
| landing-12-0-4 | unexercised | — | — | — | — |
