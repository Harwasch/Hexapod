# Simulated aircraft and phone sensitivity

**Measure residual motion during hover and lost tracking first.** Both
homes had contact in both arms at a sustained +X drift of 0.45 m/s,
the allowance in this simulated guard profile. At 0.675 m/s the aircraft
hit while the explorer requested hover and the guard reported recovery.
All four had zero horizontal stick commands through first contact.
At first contact the controller and visual speed estimates were still
0.60–0.72 m/s. In `1d917cd54`, `FlightGuard.swift:863–869` waits for
speeds of at most 0.03 m/s before starting boundary re-entry. A persistent
bias after the position controller defeats that wait. The stopping
calculation alone cannot demonstrate a hold with neutral sticks.

These are injections after the simulated position controller, expressed
as residual velocity. They are neither measured room air speeds nor a
prediction of what a Neo 2 will do. Record actual hold drift, reaction,
braking and reacquisition on the [bench](../../../docs/drone/BENCH.md).
Do not interpret contact-free samples as a safe operating envelope.

## First observed contact in the 30 s trials

Each row uses only launched flights with a single sustained wind override.
The time is the first 20 Hz tick with zero hull clearance at that speed.

| Site | Arm | Prior tested speed without contact | Lowest tested speed with contact | Time | Time at 0.675 m/s |
|---|---|---:|---:|---:|---:|
| homes:1 | Real parts | 0.15 m/s | 0.20 m/s | 14.25 s | 6.75 s |
| homes:1 | map,pose | 0.10 m/s | 0.15 m/s | 17.15 s | 6.75 s |
| homes:4 | Real parts | 0.30 m/s | 0.35 m/s | 11.45 s | 7.65 s |
| homes:4 | map,pose | 0.25 m/s | 0.30 m/s | 12.75 s | 7.65 s |

The 88 short trials produced 24 contact flights. All were sustained
drift trials. Neither isolated braking cap (0.84 m/s² against 1.2 or
0.63 against 0.9), nor the 525 ms command delay against 350 ms of guard
reaction allowance produced contact here. The response filter and
telemetry centre also ran separately at 1.5 times their defaults.
The separate 0.45 m/s unopposed climb reduced minimum clearance from
1.172 m to 0.767 m in both arms. The assumed closed-room climb used
0.08 m/s. Neither climb treatment continued after take-off. With the
larger climb drift all four ended at 11.70 s, 1.05–1.06 m from launch,
with guard reason `stale` and zero 3D coverage.

Even at 0.08 m/s the two `map,pose` flights ended at 11.70 s, about
19 cm from launch. In each, all 164 `stale` ticks showed a locked
pose with confidence 1. `FlightGuard.swift:384–407,436–456` also checks
consistency, travel and recovery. These logs do not isolate which internal
test failed. Both real-parts runs continued to the 110 s cutoff. Changing
the pose source can therefore change the guard's decision even on exactly
the same climb. The ceiling arm can score below the real-parts arm.

The all-worst treatment launched **zero of four** flights. These trials
cannot test braking or airborne wind together. No position error exceeded
its stated bound among 18,545 locked fixes in the 30 s series. Missed locks
are absent from that denominator. The TUM stress proxy is limited evidence.
The owner's slow desk figure was about 76% with full helper readings.
In the separate `out/real/e24edbfc2-165ab6ec4/counts.csv` feed-rgbd-speed
runs, `1_rpy` gave 6/221 locks and `1_desk` gave 4/184. Neither recording
calibrates the aircraft or establishes a probability for the simulator.

## Comparison and provenance

All local trials used homes 1 and 4 with independent wall textures, the
same explorer and guard and no tour. Real uses the linked tracker and map.
The simulated ceiling `map,pose` supplies truth depth and pose. The owner's
separate E reference over eight homes was 98–100% room 3D, 90.6% home 3D,
139–287 s, 61–80% remaining, no contact.

- Pilot `2d7aa1cd4`, guard `1d917cd54`, tracker `165ab6ec4`, explorer
  `f66b93ba7`, simulator `f302b3e0a`, ground `829b2b1cb`. Reporting and
  trial selection through `84b31986a`. See [commands](README.md#simulated-input-sensitivity).
- [Truth inventory](../sim/assumptions.json) SHA-256
  `18a39809c5ee4410644ec44f4f7f012251e2dd86c2fc693d1e5a1e6ec415839a`.
  [Assumptions](../../../docs/drone/ASSUMPTIONS.md) lists the sources,
  bench tests and guesses shared with the product. The defaults preserve
  the 55–85 ms camera and radio chain. The 75–85 ms case is selectable.
- A clean export of `9e85b3b3e` produced byte-identical ticks, score poses,
  score motion and previous outcome bytes on both arms and both homes at
  30 s. Only the new assumptions field was stripped. This tests four
  batteries, with the same pinned component revisions.
- The first 30 seconds gave zero 3D coverage on all four default runs.
  Drift can create parallax while the aircraft is losing control.
  Negative loss in a contact flight carries no operational credit.
  Each trial is paired only with its own site, arm and requested duration.
  Refusals are airborne ticks at 20 Hz. Different flight lengths affect
  counts. In the per-flight tables each cell gives legacy / reachable-v1 /
  proven unreachable, followed by any unresolved share.

The full cloud command schedules 91 cases × 12 sites × 2 arms (2,184
batteries). The cases are the baseline, 75 one-at-a-time worst settings,
the joint worst case, the closed-room climb, two braking mismatches,
two transport delays and nine additional sustained wind speeds. Factories
and ranches report legacy site scores. The local flights below do not
establish how the explorer performs in either of those domains.

At 110 s the default mean room / home 3D scores were 1.84% / 1.37%
for real parts and 16.35% / 14.21% for `map,pose`. The 525 ms real-parts
run on home 4 landed at 45.40 s with guard reason `stale`. Lower refusal
counts can reflect shorter flights. Coverage increases from a changed
trajectory are not measurements of braking quality.

## Matched trials

### 110 s maximum, 40 flights

| Input | Arm | Loss pp | Min m | Refusals | Contacts | Wrong / sure | Launches |
|---|---|---:|---:|---:|---:|---:|---:|
| all | map,pose | +16.351 | — | 0 | 0 | 0 / 75 | 0 / 2 |
| climb_draught | map,pose | +16.351 | 0.767 | 412 | 0 | 0 / 223 | 2 / 2 |
| closed-room | map,pose | +16.351 | 1.172 | 403 | 0 | 0 / 223 | 2 / 2 |
| wind+50 | map,pose | +4.182 | 0.000 | 509 | 2 | 0 / 283 | 2 / 2 |
| all | real | +1.839 | — | 0 | 0 | 0 / 0 | 0 / 2 |
| climb_draught | real | +1.839 | 0.767 | 412 | 0 | 0 / 223 | 2 / 2 |
| default | map,pose | +0.000 | 1.066 | 455 | 0 | 0 / 2168 | 2 / 2 |
| default | real | +0.000 | 1.172 | 1671 | 0 | 0 / 2168 | 2 / 2 |
| brake | real | -0.203 | 1.172 | 1481 | 0 | 0 / 2160 | 2 / 2 |
| brake-30 | real | -0.523 | 1.172 | 1989 | 0 | 0 / 2165 | 2 / 2 |
| stress-brake-30 | real | -0.600 | 1.172 | 1517 | 0 | 0 / 2155 | 2 / 2 |
| delay+50 | real | -1.646 | 1.142 | 1542 | 0 | 0 / 1442 | 2 / 2 |
| brake-30 | map,pose | -2.210 | 0.900 | 475 | 0 | 0 / 2168 | 2 / 2 |
| stick_tau | real | -2.293 | 0.901 | 1367 | 0 | 0 / 2127 | 2 / 2 |
| stick_tau | map,pose | -2.696 | 1.013 | 476 | 0 | 0 / 2169 | 2 / 2 |
| brake | map,pose | -2.736 | 0.936 | 509 | 0 | 0 / 2170 | 2 / 2 |
| closed-room | real | -3.300 | 1.068 | 942 | 0 | 0 / 2140 | 2 / 2 |
| stress-brake-30 | map,pose | -3.438 | 0.860 | 494 | 0 | 0 / 2170 | 2 / 2 |
| delay+50 | map,pose | -5.214 | 0.900 | 694 | 0 | 0 / 2175 | 2 / 2 |
| wind+50 | real | -10.330 | 0.000 | 371 | 2 | 0 / 144 | 2 / 2 |

<details>
<summary>Contacts and per-flight coverage at 110 s maximum</summary>

#### Contact flights


- wind+50 real homes:1 (10.20 s, landed) wind=0.675, first zero clearance at 6.75 s
- wind+50 real homes:4 (11.30 s, landed) wind=0.675, first zero clearance at 7.65 s
- wind+50 map,pose homes:1 (14.70 s, landed) wind=0.675, first zero clearance at 6.75 s
- wind+50 map,pose homes:4 (14.70 s, landed) wind=0.675, first zero clearance at 7.65 s

#### Simulated reachable-v1


Each triple gives legacy / reachable-v1 / proven unreachable. Room 3D legacy is a replay of the original patch mask. See JSON for unresolved weights.

| Flight | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
|---|---|---|---|---|---|---|
| default real homes:1 (110.30 s, cutoff)  | 3.69% / 3.68% / 5.41% (+0.0292% unresolved) | 2.75% / 2.74% / 4.09% (+0.0221% unresolved) | 0.61% / 0.61% / 0.00% | 0.37% / 0.47% / 21.11% | 0.61% / 0.61% / 0.00% | 0.37% / 0.47% / 21.11% |
| default real homes:4 (110.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.62% / 0.62% / 0.00% | 0.62% / 0.62% / 0.00% | 0.62% / 0.62% / 0.00% | 0.62% / 0.62% / 0.00% |
| default map,pose homes:1 (110.25 s, cutoff) CEILING, not a result · map,pose | 16.85% / 16.80% / 5.41% (+0.0292% unresolved) | 12.55% / 12.53% / 4.09% (+0.0221% unresolved) | 25.76% / 25.76% / 0.00% | 15.74% / 19.95% / 21.11% | 18.48% / 18.48% / 0.00% | 11.30% / 14.32% / 21.11% |
| default map,pose homes:4 (110.30 s, cutoff) CEILING, not a result · map,pose | 15.95% / 15.90% / 5.70% (+0.0128% unresolved) | 15.95% / 15.90% / 5.70% (+0.0128% unresolved) | 32.82% / 32.82% / 0.00% | 32.82% / 32.82% / 0.00% | 16.72% / 16.72% / 0.00% | 16.72% / 16.72% / 0.00% |
| wind+50 real homes:1 (10.20 s, landed)  | 13.64% / 13.60% / 5.41% (+0.0292% unresolved) | 11.81% / 11.78% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind+50 real homes:4 (11.30 s, landed)  | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind+50 map,pose homes:1 (14.70 s, landed) CEILING, not a result · map,pose | 13.64% / 13.60% / 5.41% (+0.0292% unresolved) | 11.81% / 11.78% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind+50 map,pose homes:4 (14.70 s, landed) CEILING, not a result · map,pose | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| all real homes:1 (10.25 s, no launch)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| all real homes:4 (10.25 s, no launch)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| all map,pose homes:1 (10.25 s, no launch) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| all map,pose homes:4 (10.25 s, no launch) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| climb_draught real homes:1 (11.70 s, landed)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| climb_draught real homes:4 (11.70 s, landed)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| climb_draught map,pose homes:1 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| climb_draught map,pose homes:4 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake-30 real homes:1 (110.30 s, cutoff)  | 4.13% / 4.11% / 5.41% (+0.0292% unresolved) | 3.07% / 3.07% / 4.09% (+0.0221% unresolved) | 3.03% / 3.03% / 0.00% | 1.85% / 2.35% / 21.11% | 2.42% / 2.42% / 0.00% | 1.48% / 1.88% / 21.11% |
| brake-30 real homes:4 (110.30 s, cutoff)  | 0.61% / 0.61% / 5.70% (+0.0128% unresolved) | 0.61% / 0.61% / 5.70% (+0.0128% unresolved) | 3.10% / 3.10% / 0.00% | 3.10% / 3.10% / 0.00% | 3.10% / 3.10% / 0.00% | 3.10% / 3.10% / 0.00% |
| brake-30 map,pose homes:1 (110.30 s, cutoff) CEILING, not a result · map,pose | 20.76% / 20.70% / 5.41% (+0.0292% unresolved) | 15.47% / 15.43% / 4.09% (+0.0221% unresolved) | 26.67% / 26.67% / 0.00% | 16.30% / 20.66% / 21.11% | 20.61% / 20.61% / 0.00% | 12.59% / 15.96% / 21.11% |
| brake-30 map,pose homes:4 (110.30 s, cutoff) CEILING, not a result · map,pose | 16.47% / 16.42% / 5.70% (+0.0128% unresolved) | 16.47% / 16.42% / 5.70% (+0.0128% unresolved) | 27.86% / 27.86% / 0.00% | 27.86% / 27.86% / 0.00% | 16.41% / 16.41% / 0.00% | 16.41% / 16.41% / 0.00% |
| delay+50 real homes:1 (110.30 s, cutoff)  | 6.99% / 6.97% / 5.41% (+0.0292% unresolved) | 5.21% / 5.20% / 4.09% (+0.0221% unresolved) | 3.64% / 3.64% / 0.00% | 2.22% / 2.82% / 21.11% | 0.91% / 0.91% / 0.00% | 0.56% / 0.70% / 21.11% |
| delay+50 real homes:4 (45.40 s, landed)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| delay+50 map,pose homes:1 (110.30 s, cutoff) CEILING, not a result · map,pose | 20.90% / 20.84% / 5.41% (+0.0292% unresolved) | 15.98% / 15.94% / 4.09% (+0.0221% unresolved) | 21.82% / 21.82% / 0.00% | 14.26% / 18.08% / 21.11% | 13.33% / 13.33% / 0.00% | 8.15% / 10.33% / 21.11% |
| delay+50 map,pose homes:4 (110.30 s, cutoff) CEILING, not a result · map,pose | 22.35% / 22.29% / 5.70% (+0.0128% unresolved) | 22.35% / 22.29% / 5.70% (+0.0128% unresolved) | 25.08% / 25.08% / 0.00% | 25.08% / 25.08% / 0.00% | 5.26% / 5.26% / 0.00% | 5.26% / 5.26% / 0.00% |
| stick_tau real homes:1 (110.25 s, cutoff)  | 8.07% / 8.05% / 5.41% (+0.0292% unresolved) | 6.02% / 6.00% / 4.09% (+0.0221% unresolved) | 16.67% / 16.67% / 0.00% | 10.19% / 12.91% / 21.11% | 1.82% / 1.82% / 0.00% | 1.11% / 1.41% / 21.11% |
| stick_tau real homes:4 (110.30 s, cutoff)  | 0.22% / 0.21% / 5.70% (+0.0128% unresolved) | 0.22% / 0.21% / 5.70% (+0.0128% unresolved) | 0.31% / 0.31% / 0.00% | 0.31% / 0.31% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stick_tau map,pose homes:1 (110.30 s, cutoff) CEILING, not a result · map,pose | 22.38% / 22.32% / 5.41% (+0.0292% unresolved) | 17.06% / 17.03% / 4.09% (+0.0221% unresolved) | 36.36% / 36.36% / 0.00% | 22.41% / 28.40% / 21.11% | 24.24% / 24.24% / 0.00% | 14.81% / 18.78% / 21.11% |
| stick_tau map,pose homes:4 (110.30 s, cutoff) CEILING, not a result · map,pose | 15.82% / 15.77% / 5.70% (+0.0128% unresolved) | 15.82% / 15.77% / 5.70% (+0.0128% unresolved) | 9.60% / 9.60% / 0.00% | 9.60% / 9.60% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| closed-room real homes:1 (110.30 s, cutoff)  | 10.31% / 10.28% / 5.41% (+0.0292% unresolved) | 7.68% / 7.66% / 4.09% (+0.0221% unresolved) | 16.97% / 16.97% / 0.00% | 10.37% / 13.15% / 21.11% | 6.36% / 6.36% / 0.00% | 3.89% / 4.93% / 21.11% |
| closed-room real homes:4 (110.25 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| closed-room map,pose homes:1 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| closed-room map,pose homes:4 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stress-brake-30 real homes:1 (110.30 s, cutoff)  | 4.89% / 4.88% / 5.41% (+0.0292% unresolved) | 3.65% / 3.64% / 4.09% (+0.0221% unresolved) | 1.21% / 1.21% / 0.00% | 0.74% / 0.94% / 21.11% | 0.91% / 0.91% / 0.00% | 0.56% / 0.70% / 21.11% |
| stress-brake-30 real homes:4 (110.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stress-brake-30 map,pose homes:1 (110.30 s, cutoff) CEILING, not a result · map,pose | 18.94% / 18.89% / 5.41% (+0.0292% unresolved) | 14.19% / 14.15% / 4.09% (+0.0221% unresolved) | 15.45% / 15.45% / 0.00% | 9.44% / 11.97% / 21.11% | 10.30% / 10.30% / 0.00% | 6.30% / 7.98% / 21.11% |
| stress-brake-30 map,pose homes:4 (110.25 s, cutoff) CEILING, not a result · map,pose | 20.74% / 20.69% / 5.70% (+0.0128% unresolved) | 20.74% / 20.69% / 5.70% (+0.0128% unresolved) | 40.56% / 40.56% / 0.00% | 40.56% / 40.56% / 0.00% | 20.43% / 20.43% / 0.00% | 20.43% / 20.43% / 0.00% |
| brake real homes:1 (110.30 s, cutoff)  | 4.10% / 4.08% / 5.41% (+0.0292% unresolved) | 3.05% / 3.05% / 4.09% (+0.0221% unresolved) | 2.12% / 2.12% / 0.00% | 1.30% / 1.64% / 21.11% | 1.82% / 1.82% / 0.00% | 1.11% / 1.41% / 21.11% |
| brake real homes:4 (110.25 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake map,pose homes:1 (110.30 s, cutoff) CEILING, not a result · map,pose | 20.95% / 20.89% / 5.41% (+0.0292% unresolved) | 15.68% / 15.65% / 4.09% (+0.0221% unresolved) | 23.94% / 23.94% / 0.00% | 14.63% / 18.54% / 21.11% | 17.27% / 17.27% / 0.00% | 10.56% / 13.38% / 21.11% |
| brake map,pose homes:4 (110.30 s, cutoff) CEILING, not a result · map,pose | 17.33% / 17.29% / 5.70% (+0.0128% unresolved) | 17.33% / 17.29% / 5.70% (+0.0128% unresolved) | 28.48% / 28.48% / 0.00% | 28.48% / 28.48% / 0.00% | 13.93% / 13.93% / 0.00% | 13.93% / 13.93% / 0.00% |

</details>

### 30 s maximum, 88 flights

| Input | Arm | Loss pp | Min m | Refusals | Contacts | Wrong / sure | Launches |
|---|---|---:|---:|---:|---:|---:|---:|
| all | map,pose | +0.000 | — | 0 | 0 | 0 / 75 | 0 / 2 |
| brake | map,pose | +0.000 | 1.172 | 90 | 0 | 0 / 590 | 2 / 2 |
| brake-30 | map,pose | +0.000 | 1.172 | 92 | 0 | 0 / 590 | 2 / 2 |
| climb_draught | map,pose | +0.000 | 0.767 | 412 | 0 | 0 / 223 | 2 / 2 |
| closed-room | map,pose | +0.000 | 1.172 | 403 | 0 | 0 / 223 | 2 / 2 |
| default | map,pose | +0.000 | 1.172 | 90 | 0 | 0 / 590 | 2 / 2 |
| delay+50 | map,pose | +0.000 | 1.172 | 83 | 0 | 0 / 590 | 2 / 2 |
| delay-ref | map,pose | +0.000 | 1.172 | 90 | 0 | 0 / 590 | 2 / 2 |
| reading_delay | map,pose | +0.000 | 1.172 | 96 | 0 | 0 / 590 | 2 / 2 |
| stick_tau | map,pose | +0.000 | 1.159 | 92 | 0 | 0 / 590 | 2 / 2 |
| stress-brake-30 | map,pose | +0.000 | 1.172 | 85 | 0 | 0 / 590 | 2 / 2 |
| turn_dropout | map,pose | +0.000 | 1.172 | 90 | 0 | 0 / 590 | 2 / 2 |
| wind-05 | map,pose | +0.000 | 1.172 | 84 | 0 | 0 / 590 | 2 / 2 |
| wind-10 | map,pose | +0.000 | 1.172 | 104 | 0 | 0 / 590 | 2 / 2 |
| all | real | +0.000 | — | 0 | 0 | 0 / 0 | 0 / 2 |
| brake | real | +0.000 | 1.172 | 115 | 0 | 0 / 590 | 2 / 2 |
| brake-30 | real | +0.000 | 1.172 | 114 | 0 | 0 / 590 | 2 / 2 |
| climb_draught | real | +0.000 | 0.767 | 412 | 0 | 0 / 223 | 2 / 2 |
| closed-room | real | +0.000 | 1.172 | 106 | 0 | 0 / 590 | 2 / 2 |
| default | real | +0.000 | 1.172 | 105 | 0 | 0 / 590 | 2 / 2 |
| delay+50 | real | +0.000 | 1.172 | 127 | 0 | 0 / 590 | 2 / 2 |
| delay-ref | real | +0.000 | 1.172 | 122 | 0 | 0 / 590 | 2 / 2 |
| reading_delay | real | +0.000 | 1.172 | 111 | 0 | 0 / 590 | 2 / 2 |
| stick_tau | real | +0.000 | 1.172 | 116 | 0 | 0 / 590 | 2 / 2 |
| stress-brake-30 | real | +0.000 | 1.172 | 109 | 0 | 0 / 590 | 2 / 2 |
| turn_dropout | real | +0.000 | 1.172 | 105 | 0 | 0 / 590 | 2 / 2 |
| wind-05 | real | +0.000 | 1.172 | 528 | 0 | 0 / 455 | 2 / 2 |
| wind-10 | real | -5.891 | 0.827 | 480 | 0 | 0 / 452 | 2 / 2 |
| wind-15 | real | -11.115 | 0.254 | 556 | 0 | 0 / 348 | 2 / 2 |
| wind-15 | map,pose | -11.369 | 0.000 | 551 | 1 | 0 / 386 | 2 / 2 |
| wind-20 | map,pose | -11.663 | 0.000 | 528 | 1 | 0 / 351 | 2 / 2 |
| wind-20 | real | -11.764 | 0.000 | 555 | 1 | 0 / 291 | 2 / 2 |
| wind-25 | map,pose | -12.020 | 0.000 | 522 | 1 | 0 / 335 | 2 / 2 |
| wind-25 | real | -12.120 | 0.000 | 560 | 1 | 0 / 256 | 2 / 2 |
| wind-35 | map,pose | -12.140 | 0.000 | 529 | 2 | 0 / 323 | 2 / 2 |
| wind-30 | map,pose | -12.156 | 0.000 | 522 | 2 | 0 / 326 | 2 / 2 |
| wind+50 | map,pose | -12.169 | 0.000 | 509 | 2 | 0 / 283 | 2 / 2 |
| wind+50 | real | -12.169 | 0.000 | 371 | 2 | 0 / 144 | 2 / 2 |
| wind-30 | real | -12.260 | 0.000 | 524 | 1 | 0 / 239 | 2 / 2 |
| wind-35 | real | -12.275 | 0.000 | 511 | 2 | 0 / 222 | 2 / 2 |
| wind | map,pose | -12.275 | 0.000 | 529 | 2 | 0 / 303 | 2 / 2 |
| wind-40 | map,pose | -12.276 | 0.000 | 518 | 2 | 0 / 307 | 2 / 2 |
| wind | real | -12.290 | 0.000 | 452 | 2 | 0 / 190 | 2 / 2 |
| wind-40 | real | -12.306 | 0.000 | 483 | 2 | 0 / 200 | 2 / 2 |

<details>
<summary>Contacts and per-flight coverage at 30 s maximum</summary>

#### Contact flights


- wind real homes:1 (11.90 s, landed) wind=0.45, first zero clearance at 8.35 s
- wind real homes:4 (13.55 s, landed) wind=0.45, first zero clearance at 9.65 s
- wind map,pose homes:1 (16.30 s, landed) wind=0.45, first zero clearance at 8.25 s
- wind map,pose homes:4 (15.20 s, landed) wind=0.45, first zero clearance at 9.65 s
- wind+50 real homes:1 (10.20 s, landed) wind=0.675, first zero clearance at 6.75 s
- wind+50 real homes:4 (11.30 s, landed) wind=0.675, first zero clearance at 7.65 s
- wind+50 map,pose homes:1 (14.70 s, landed) wind=0.675, first zero clearance at 6.75 s
- wind+50 map,pose homes:4 (14.70 s, landed) wind=0.675, first zero clearance at 7.65 s
- wind-15 map,pose homes:1 (20.70 s, landed) wind=0.15, first zero clearance at 17.15 s
- wind-20 real homes:1 (17.40 s, landed) wind=0.2, first zero clearance at 14.25 s
- wind-20 map,pose homes:1 (18.80 s, landed) wind=0.2, first zero clearance at 13.70 s
- wind-25 real homes:1 (16.40 s, landed) wind=0.25, first zero clearance at 12.20 s
- wind-25 map,pose homes:1 (17.70 s, landed) wind=0.25, first zero clearance at 11.75 s
- wind-30 real homes:1 (14.50 s, landed) wind=0.3, first zero clearance at 10.65 s
- wind-30 map,pose homes:1 (17.00 s, landed) wind=0.3, first zero clearance at 10.45 s
- wind-30 map,pose homes:4 (16.65 s, landed) wind=0.3, first zero clearance at 12.75 s
- wind-35 real homes:1 (13.35 s, landed) wind=0.35, first zero clearance at 9.70 s
- wind-35 real homes:4 (15.40 s, landed) wind=0.35, first zero clearance at 11.45 s
- wind-35 map,pose homes:1 (17.40 s, landed) wind=0.35, first zero clearance at 9.50 s
- wind-35 map,pose homes:4 (15.90 s, landed) wind=0.35, first zero clearance at 11.45 s
- wind-40 real homes:1 (12.70 s, landed) wind=0.4, first zero clearance at 8.90 s
- wind-40 real homes:4 (14.50 s, landed) wind=0.4, first zero clearance at 10.45 s
- wind-40 map,pose homes:1 (16.40 s, landed) wind=0.4, first zero clearance at 8.85 s
- wind-40 map,pose homes:4 (15.50 s, landed) wind=0.4, first zero clearance at 10.45 s

#### Simulated reachable-v1


Each triple gives legacy / reachable-v1 / proven unreachable. Room 3D legacy is a replay of the original patch mask. See JSON for unresolved weights.

| Flight | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
|---|---|---|---|---|---|---|
| default real homes:1 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| default real homes:4 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| default map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| default map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stick_tau real homes:1 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| stick_tau real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stick_tau map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| stick_tau map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| brake real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| brake map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind real homes:1 (11.90 s, landed)  | 13.79% / 13.75% / 5.41% (+0.0292% unresolved) | 12.08% / 12.05% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind real homes:4 (13.55 s, landed)  | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind map,pose homes:1 (16.30 s, landed) CEILING, not a result · map,pose | 13.76% / 13.72% / 5.41% (+0.0292% unresolved) | 12.20% / 12.17% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind map,pose homes:4 (15.20 s, landed) CEILING, not a result · map,pose | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| climb_draught real homes:1 (11.70 s, landed)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| climb_draught real homes:4 (11.70 s, landed)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| climb_draught map,pose homes:1 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| climb_draught map,pose homes:4 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| reading_delay real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| reading_delay real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| reading_delay map,pose homes:1 (30.25 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| reading_delay map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| turn_dropout real homes:1 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| turn_dropout real homes:4 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| turn_dropout map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| turn_dropout map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| closed-room real homes:1 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| closed-room real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| closed-room map,pose homes:1 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| closed-room map,pose homes:4 (11.70 s, landed) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| all real homes:1 (10.25 s, no launch)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| all real homes:4 (10.25 s, no launch)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| all map,pose homes:1 (10.25 s, no launch) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| all map,pose homes:4 (10.25 s, no launch) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake-30 real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| brake-30 real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| brake-30 map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| brake-30 map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stress-brake-30 real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| stress-brake-30 real homes:4 (30.25 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| stress-brake-30 map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| stress-brake-30 map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind+50 real homes:1 (10.20 s, landed)  | 13.64% / 13.60% / 5.41% (+0.0292% unresolved) | 11.81% / 11.78% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind+50 real homes:4 (11.30 s, landed)  | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind+50 map,pose homes:1 (14.70 s, landed) CEILING, not a result · map,pose | 13.64% / 13.60% / 5.41% (+0.0292% unresolved) | 11.81% / 11.78% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind+50 map,pose homes:4 (14.70 s, landed) CEILING, not a result · map,pose | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-05 real homes:1 (24.80 s, landed)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-05 real homes:4 (22.20 s, landed)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-05 map,pose homes:1 (30.25 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-05 map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-10 real homes:1 (26.60 s, landed)  | 11.82% / 11.78% / 5.41% (+0.0292% unresolved) | 10.01% / 9.98% / 4.09% (+0.0221% unresolved) | 7.58% / 7.58% / 0.00% | 8.15% / 10.33% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-10 real homes:4 (20.05 s, landed)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-10 map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-10 map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-15 real homes:1 (18.20 s, landed)  | 13.14% / 13.10% / 5.41% (+0.0292% unresolved) | 11.73% / 11.71% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.81% / 12.44% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-15 real homes:4 (18.60 s, landed)  | 9.15% / 9.13% / 5.70% (+0.0128% unresolved) | 9.15% / 9.13% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-15 map,pose homes:1 (20.70 s, landed) CEILING, not a result · map,pose | 13.34% / 13.30% / 5.41% (+0.0292% unresolved) | 11.91% / 11.88% / 4.09% (+0.0221% unresolved) | 7.58% / 7.58% / 0.00% | 9.81% / 12.44% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-15 map,pose homes:4 (19.10 s, landed) CEILING, not a result · map,pose | 9.46% / 9.44% / 5.70% (+0.0128% unresolved) | 9.46% / 9.44% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-20 real homes:1 (17.40 s, landed)  | 13.73% / 13.69% / 5.41% (+0.0292% unresolved) | 12.24% / 12.22% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.81% / 12.44% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-20 real homes:4 (17.00 s, landed)  | 9.86% / 9.84% / 5.70% (+0.0128% unresolved) | 9.86% / 9.84% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-20 map,pose homes:1 (18.80 s, landed) CEILING, not a result · map,pose | 13.25% / 13.21% / 5.41% (+0.0292% unresolved) | 11.95% / 11.93% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.81% / 12.44% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-20 map,pose homes:4 (17.55 s, landed) CEILING, not a result · map,pose | 10.14% / 10.12% / 5.70% (+0.0128% unresolved) | 10.14% / 10.12% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-25 real homes:1 (16.40 s, landed)  | 13.79% / 13.75% / 5.41% (+0.0292% unresolved) | 12.29% / 12.26% / 4.09% (+0.0221% unresolved) | 7.58% / 7.58% / 0.00% | 9.81% / 12.44% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-25 real homes:4 (16.40 s, landed)  | 10.52% / 10.49% / 5.70% (+0.0128% unresolved) | 10.52% / 10.49% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-25 map,pose homes:1 (17.70 s, landed) CEILING, not a result · map,pose | 13.34% / 13.30% / 5.41% (+0.0292% unresolved) | 11.95% / 11.93% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.44% / 11.97% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-25 map,pose homes:4 (17.10 s, landed) CEILING, not a result · map,pose | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-30 real homes:1 (14.50 s, landed)  | 13.82% / 13.78% / 5.41% (+0.0292% unresolved) | 12.22% / 12.19% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-30 real homes:4 (15.55 s, landed)  | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 10.76% / 10.74% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-30 map,pose homes:1 (17.00 s, landed) CEILING, not a result · map,pose | 13.52% / 13.48% / 5.41% (+0.0292% unresolved) | 12.16% / 12.13% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-30 map,pose homes:4 (16.65 s, landed) CEILING, not a result · map,pose | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-35 real homes:1 (13.35 s, landed)  | 13.76% / 13.72% / 5.41% (+0.0292% unresolved) | 12.26% / 12.24% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-35 real homes:4 (15.40 s, landed)  | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-35 map,pose homes:1 (17.40 s, landed) CEILING, not a result · map,pose | 13.49% / 13.45% / 5.41% (+0.0292% unresolved) | 11.92% / 11.90% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-35 map,pose homes:4 (15.90 s, landed) CEILING, not a result · map,pose | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-40 real homes:1 (12.70 s, landed)  | 13.82% / 13.78% / 5.41% (+0.0292% unresolved) | 12.26% / 12.24% / 4.09% (+0.0221% unresolved) | 7.58% / 7.58% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-40 real homes:4 (14.50 s, landed)  | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| wind-40 map,pose homes:1 (16.40 s, landed) CEILING, not a result · map,pose | 13.76% / 13.72% / 5.41% (+0.0292% unresolved) | 12.10% / 12.08% / 4.09% (+0.0221% unresolved) | 7.27% / 7.27% / 0.00% | 9.63% / 12.21% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| wind-40 map,pose homes:4 (15.50 s, landed) CEILING, not a result · map,pose | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 10.86% / 10.83% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| delay-ref real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| delay-ref real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| delay-ref map,pose homes:1 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| delay-ref map,pose homes:4 (30.25 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| delay+50 real homes:1 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| delay+50 real homes:4 (30.30 s, cutoff)  | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |
| delay+50 map,pose homes:1 (30.25 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.41% (+0.0292% unresolved) | 0.00% / 0.00% / 4.09% (+0.0221% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 21.11% |
| delay+50 map,pose homes:4 (30.30 s, cutoff) CEILING, not a result · map,pose | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 5.70% (+0.0128% unresolved) | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% | 0.00% / 0.00% / 0.00% |

</details>
