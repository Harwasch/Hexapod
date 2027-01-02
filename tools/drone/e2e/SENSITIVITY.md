# Simulated sensitivity — the first table used the old guard 1d917cd54

**The earlier perfect-position draught runs are NOT an upper limit.** The
`map,pose` arm supplies no independent place confirmation
(`PoseEstimate.place`). Only those confirmations can pay back the
guard's 0.5 m blind steering allowance.

The separate **UPPER LIMIT** column in `upper_place.py OUT` offers
independent truth through `PoseEstimate.place` for each delivered picture
or for the first picture at least 4, 8 or 16 s after the previous offer.
Each has its own exposure time and picture ID. The horizontal and vertical
absolute limits are 10 cm each (the widest allowed by 81e0b7f2a, an
assumption for these perfect observations). The guard still decides whether
the views confirm one another. Zero confirmations can follow many offers.
These rows must never be pooled with an ordinary ceiling or flight.

**[Through-touchdown correction](#through-touchdown-with-guards-1d917cd54-and-81e0b7f2a)**.
The earlier 60 contact-free flights with guard `81e0b7f2a` lost the draught
at LAND. With wind through descent this guard had **15 contacts in 126
scorable trials**, all during landing. It touched down outside the confirmed
radius 54 times in 118 landings. Old guard `1d917cd54` had 55 contacts in
127 trials and 82 outside in 110 landings. Neither result establishes safety.

**Simulated DroneTracker · position easier than real**

## Original observations with guard 1d917cd54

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

## First observed contact in the 30 s trials with old guard 1d917cd54

Each row uses only launched flights with a single sustained wind override.
The time is the first 20 Hz tick with zero hull clearance at that speed.

**In this first table the draught stopped at the touchdown command, before descent.**

| Site (guard 1d917cd54) | Arm | Prior tested speed without contact | Lowest tested speed with contact | Time | Time at 0.675 m/s |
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

## Matched trials with old guard 1d917cd54

### 110 s maximum, 40 flights

| Input (guard 1d917cd54) | Arm | Loss pp | Min m | Refusals | Contacts | Wrong / sure | Launches |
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

| Flight (guard 1d917cd54) | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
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

| Input (guard 1d917cd54) | Arm | Loss pp | Min m | Refusals | Contacts | Wrong / sure | Launches |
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

| Flight (guard 1d917cd54) | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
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

## Sustained drift with guards 1d917cd54 and 81e0b7f2a

These historical trials stopped the draught at the landing command.

We changed **both** the guard and the tracker. This comparison cannot
attribute a difference to either component alone. Old used tracker
`165ab6ec4`, new used `ea9853aa5`. The temporary comparison build joined
only the two additional rotation-bound fields from the tracker's copy
of `Seams.swift`. No guard, tracker or explorer decisions were edited.

**Inside** means at or below the simulated profile's 0.45 m/s wind
allowance, including 0.45. **Outside** is 0.675 m/s. The distinction matters.
The camera outage calculation in `81e0b7f2a` uses at least 0.45 m/s when
expanding the uncertain position. The guard's lasting-draught test
(`HoldRoomTests.swift:692`) uses 0.03 and 0.06 m/s with simulated place
proofs. An allowance in a calculation does not demonstrate a sustained
hold at that speed. The new hold correction is capped at 0.20 m/s in
open space and 0.15 m/s on the previously flown path.

The paired runs use seeds 1 and 4 of `homes`, independent wall textures,
realistic readings, no landing answer, no route oracle, explorer
`f66b93ba7`, simulator `f302b3e0a`, landing matcher `829b2b1cb` and
the inventory hash above. Only the persistent world +X residual changes.
The original vertical take-off and camera are preserved. The 40 old
short runs come from the original saved ticks. The 20 long old runs
use their original pilot. Each new trial starts from launch. A longer
trial that ends early may repeat exactly the same contact as the shorter one.

Real uses the linked tracker and estimated map. The `map,pose` arm
substitutes a perfect pose at exposure and dense depth. Its synthetic
pose does not include an independent phone-scan place proof. Ordinary
camera confidence and independent place confirmation are separate checks.

First contact is the first 20 Hz tick showing swept contact for the new
pilot or zero minimum hull clearance for the historical pilot, checked
against the final contact flag. Min includes descent past objects. Drift
is peak downwind displacement since launch up to the first actual stick
opposing the flow, or up to first contact or the end of flight if no
such order arrived. @ gives that first order's tick, with — for none.
A command may be too weak to reverse the motion. Land and cut are actual
landing and time cutoff, followed by elapsed seconds and the last guard
reason. The clock starts before launch.

**No contact remained in the new configuration.** Every new flight steered
against the drift, then the guard demanded an emergency landing. No new
flight stayed up for 30 seconds. Each of the 20 longer requests produced
identical ticks to its matching short request. They are 20 additional
executions, with no extra time aloft.

- Inside the 0.45 m/s allowance the old pair had 20/36 contacts in short
  runs and 10/20 in long runs. The new pair had 0/36 and 0/20 respectively.
  Outside it the short comparison was 4/4 against 0/4.
- New real-parts flights first steered after 0.121–0.271 m of drift.
  With `map,pose` this was 0.059–0.145 m. The largest displacement before
  touchdown was 0.692 m. No tick confirmed the three independent place
  proofs required by `de17454c9`. The ordinary correction and earlier
  landing ran. The long-term correction from `SlowSum` remained zero.
- **Important simulator limitation.** In this paired replay the historical
  residual term is added only in normal flight. As soon as the aircraft
  enters descent its horizontal target becomes zero and the residual
  vanishes. Momentum still decays over the original 160 ms response.
  These outcomes establish neither a hold for 110 s nor safety if the
  disturbance continues during descent.

### What the guard could do on the last tick before LAND

In the new pair at 0.45 m/s the real-parts estimate remained locked on
tick 91. The two controllers reported +0.299 and +0.300 m/s along X.
The camera estimates gave +0.305 and +0.328 m/s. The guard returned
−0.0439 and −0.0438 of full right stick. With `map,pose` the last
pre-LAND tick was 83, both locked, with −0.0667 right stick. Full
horizontal speed was 3 m/s. Neither correction cancelled the residual.

At every flying tick the diagnostic ran the original wish on a copy of
the pre-tick guard and checked the reason, action and sticks against the
live decision. Four other copies tried −X at 0.05, 0.15, 0.20 m/s and
the injected speed. On tick 91 the real-parts copies returned the same
horizontal correction as the original. On tick 83 the `map,pose` copies
returned −0.050 of horizontal stick projected along X. The next tick
in both cases set `noRoom` and emergency LAND, with no opposing stick
available in any of those probes. See `81e0b7f2a`, `FlightGuard.swift`
lines 296–313, 751–800 and 1066–1125. These are sampled requests, not
an exhaustive search of all possible controls.

### Old contact ticks

At every old contact on the previous tick, both the visual and controller
speed exceeded 0.03 m/s with a usable lock. The explorer requested
hover and the decision was `recovering`. The old guard at
`FlightGuard.swift:863–869` required settling before initial re-entry
and returned neutral. Changing the requested lateral stick could not
get through that branch. LAND arrived after impact. The following rows
give the first tick with zero clearance, start of the uninterrupted
recovery decision sequence, and preceding tick's measured speeds (m/s),
lock and actual right stick. The final column is the first LAND tick.

| Window s (guard 1d917cd54) | Home | Arm | m/s | Hit | Recovery start | Reason | Wish | Visual | Controller | Locked | Stick | LAND |
|---:|---|---|---:|---:|---:|---|---|---:|---:|---|---:|---:|
| 30 | 1 | map,pose | 0.15 | 338 | 229 | recovering | hover | 0.07 | 0.06 | yes | 0.000 | 347 |
| 30 | 1 | map,pose | 0.2 | 269 | 191 | recovering | hover | 0.13 | 0.13 | yes | 0.000 | 309 |
| 30 | 1 | real | 0.2 | 280 | 172 | recovering | hover | 0.12 | 0.10 | yes | 0.000 | 281 |
| 30 | 1 | map,pose | 0.25 | 230 | 168 | recovering | hover | 0.18 | 0.17 | yes | 0.000 | 286 |
| 30 | 1 | real | 0.25 | 239 | 154 | recovering | hover | 0.17 | 0.20 | yes | 0.000 | 261 |
| 30 | 1 | map,pose | 0.3 | 204 | 157 | recovering | hover | 0.23 | 0.22 | yes | 0.000 | 273 |
| 30 | 4 | map,pose | 0.3 | 250 | 201 | recovering | hover | 0.24 | 0.23 | yes | 0.000 | 267 |
| 30 | 1 | real | 0.3 | 208 | 138 | recovering | hover | 0.28 | 0.30 | yes | 0.000 | 223 |
| 30 | 1 | map,pose | 0.35 | 185 | 144 | recovering | hover | 0.30 | 0.28 | yes | 0.000 | 280 |
| 30 | 4 | map,pose | 0.35 | 224 | 182 | recovering | hover | 0.29 | 0.27 | yes | 0.000 | 251 |
| 30 | 1 | real | 0.35 | 189 | 133 | recovering | hover | 0.29 | 0.30 | yes | 0.000 | 201 |
| 30 | 4 | real | 0.35 | 224 | 168 | recovering | hover | 0.28 | 0.20 | yes | 0.000 | 241 |
| 30 | 1 | map,pose | 0.4 | 172 | 136 | recovering | hover | 0.35 | 0.34 | yes | 0.000 | 261 |
| 30 | 4 | map,pose | 0.4 | 204 | 168 | recovering | hover | 0.34 | 0.33 | yes | 0.000 | 243 |
| 30 | 1 | real | 0.4 | 173 | 124 | recovering | hover | 0.39 | 0.40 | yes | 0.000 | 186 |
| 30 | 4 | real | 0.4 | 204 | 155 | recovering | hover | 0.30 | 0.30 | yes | 0.000 | 222 |
| 30 | 1 | map,pose | 0.45 | 160 | 131 | recovering | hover | 0.41 | 0.39 | yes | 0.000 | 259 |
| 30 | 4 | map,pose | 0.45 | 188 | 157 | recovering | hover | 0.40 | 0.39 | yes | 0.000 | 236 |
| 30 | 1 | real | 0.45 | 162 | 116 | recovering | hover | 0.43 | 0.40 | yes | 0.000 | 171 |
| 30 | 4 | real | 0.45 | 188 | 143 | recovering | hover | 0.41 | 0.40 | yes | 0.000 | 205 |
| 30 | 1 | map,pose | 0.675 | 130 | 110 | recovering | hover | 0.64 | 0.63 | yes | 0.000 | 227 |
| 30 | 4 | map,pose | 0.675 | 148 | 129 | recovering | hover | 0.65 | 0.62 | yes | 0.000 | 226 |
| 30 | 1 | real | 0.675 | 130 | 99 | recovering | hover | 0.72 | 0.60 | yes | 0.000 | 136 |
| 30 | 4 | real | 0.675 | 148 | 118 | recovering | hover | 0.60 | 0.60 | yes | 0.000 | 159 |
| 110 | 1 | map,pose | 0.15 | 338 | 229 | recovering | hover | 0.07 | 0.06 | yes | 0.000 | 347 |
| 110 | 1 | map,pose | 0.2 | 269 | 191 | recovering | hover | 0.13 | 0.13 | yes | 0.000 | 309 |
| 110 | 1 | real | 0.2 | 280 | 172 | recovering | hover | 0.12 | 0.10 | yes | 0.000 | 281 |
| 110 | 1 | map,pose | 0.3 | 204 | 157 | recovering | hover | 0.23 | 0.22 | yes | 0.000 | 273 |
| 110 | 4 | map,pose | 0.3 | 250 | 201 | recovering | hover | 0.24 | 0.23 | yes | 0.000 | 267 |
| 110 | 1 | real | 0.3 | 208 | 138 | recovering | hover | 0.28 | 0.30 | yes | 0.000 | 223 |
| 110 | 1 | map,pose | 0.45 | 160 | 131 | recovering | hover | 0.41 | 0.39 | yes | 0.000 | 259 |
| 110 | 4 | map,pose | 0.45 | 188 | 157 | recovering | hover | 0.40 | 0.39 | yes | 0.000 | 236 |
| 110 | 1 | real | 0.45 | 162 | 116 | recovering | hover | 0.43 | 0.40 | yes | 0.000 | 171 |
| 110 | 4 | real | 0.45 | 188 | 143 | recovering | hover | 0.41 | 0.40 | yes | 0.000 | 205 |

## Paired flight results

### 30 s limit

| Home | Arm | m/s | 1d917cd54 hit s | Min m | Drift m @ tick | End s | 81e0b7f2a hit s | Min m | Drift m @ tick | End s |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| 1 | real | 0.05 | no | 1.172 | 0.136 @ 126 | land 24.80 stale | no | 1.172 | 0.121 @ 120 | land 16.80 stale |
| 1 | real | 0.1 | no | 0.827 | 0.157 @ 100 | land 26.60 blocked | no | 1.172 | 0.133 @ 95 | land 11.85 blocked |
| 1 | real | 0.15 | no | 0.254 | 1.811 @ — | land 18.20 blocked | no | 1.172 | 0.145 @ 87 | land 9.10 blocked |
| 1 | real | 0.2 | yes 14.25 | 0.000 | 2.089 @ — | land 17.40 blocked | no | 1.172 | 0.156 @ 83 | land 8.60 blocked |
| 1 | real | 0.25 | yes 12.20 | 0.000 | 2.092 @ — | land 16.40 stale | no | 1.172 | 0.172 @ 81 | land 8.40 blocked |
| 1 | real | 0.3 | yes 10.65 | 0.000 | 2.097 @ — | land 14.50 stale | no | 1.172 | 0.178 @ 79 | land 8.20 blocked |
| 1 | real | 0.35 | yes 9.70 | 0.000 | 2.098 @ — | land 13.35 stale | no | 1.172 | 0.208 @ 79 | land 8.20 blocked |
| 1 | real | 0.4 | yes 8.90 | 0.000 | 2.090 @ — | land 12.70 stale | no | 1.172 | 0.199 @ 77 | land 8.10 blocked |
| 1 | real | 0.45 | yes 8.35 | 0.000 | 2.106 @ — | land 11.90 stale | no | 1.172 | 0.225 @ 77 | land 8.00 blocked |
| 1 | real | 0.675 | yes 6.75 | 0.000 | 2.101 @ — | land 10.20 stale | no | 1.172 | 0.240 @ 74 | land 7.70 blocked |
| 1 | map,pose | 0.05 | no | 1.172 | 0.063 @ 95 | cut 30.25 explorer | no | 1.172 | 0.059 @ 93 | land 28.20 blocked |
| 1 | map,pose | 0.1 | no | 1.172 | 0.076 @ 83 | cut 30.30 explorer | no | 1.172 | 0.067 @ 81 | land 14.00 blocked |
| 1 | map,pose | 0.15 | yes 17.15 | 0.000 | 2.090 @ — | land 20.70 blocked | no | 1.172 | 0.074 @ 77 | land 8.95 blocked |
| 1 | map,pose | 0.2 | yes 13.70 | 0.000 | 2.091 @ — | land 18.80 blocked | no | 1.172 | 0.071 @ 74 | land 7.80 blocked |
| 1 | map,pose | 0.25 | yes 11.75 | 0.000 | 2.092 @ — | land 17.70 blocked | no | 1.172 | 0.088 @ 74 | land 7.60 blocked |
| 1 | map,pose | 0.3 | yes 10.45 | 0.000 | 2.095 @ — | land 17.00 blocked | no | 1.172 | 0.092 @ 73 | land 7.55 blocked |
| 1 | map,pose | 0.35 | yes 9.50 | 0.000 | 2.100 @ — | land 17.40 blocked | no | 1.172 | 0.107 @ 73 | land 7.60 blocked |
| 1 | map,pose | 0.4 | yes 8.85 | 0.000 | 2.104 @ — | land 16.40 blocked | no | 1.172 | 0.123 @ 73 | land 7.60 blocked |
| 1 | map,pose | 0.45 | yes 8.25 | 0.000 | 2.099 @ — | land 16.30 blocked | no | 1.172 | 0.138 @ 73 | land 7.60 blocked |
| 1 | map,pose | 0.675 | yes 6.75 | 0.000 | 2.101 @ — | land 14.70 blocked | no | 1.172 | 0.145 @ 71 | land 7.45 blocked |
| 4 | real | 0.05 | no | 1.172 | 0.125 @ 122 | land 22.20 stale | no | 1.172 | 0.123 @ 121 | land 19.30 blocked |
| 4 | real | 0.1 | no | 1.140 | 0.161 @ 101 | land 20.05 blocked | no | 1.172 | 0.124 @ 93 | land 9.80 blocked |
| 4 | real | 0.15 | no | 0.551 | 1.784 @ — | land 18.60 blocked | no | 1.172 | 0.145 @ 87 | land 9.10 blocked |
| 4 | real | 0.2 | no | 0.558 | 2.050 @ — | land 17.00 blocked | no | 1.172 | 0.147 @ 82 | land 8.60 blocked |
| 4 | real | 0.25 | no | 0.258 | 2.400 @ — | land 16.40 blocked | no | 1.172 | 0.148 @ 79 | land 8.15 blocked |
| 4 | real | 0.3 | no | 0.040 | 2.619 @ — | land 15.55 blocked | no | 1.172 | 0.178 @ 79 | land 8.20 blocked |
| 4 | real | 0.35 | yes 11.45 | 0.000 | 2.702 @ — | land 15.40 blocked | no | 1.172 | 0.174 @ 77 | land 8.10 blocked |
| 4 | real | 0.4 | yes 10.45 | 0.000 | 2.706 @ — | land 14.50 stale | no | 1.172 | 0.199 @ 77 | land 8.00 blocked |
| 4 | real | 0.45 | yes 9.65 | 0.000 | 2.698 @ — | land 13.55 stale | no | 1.172 | 0.224 @ 77 | land 7.95 blocked |
| 4 | real | 0.675 | yes 7.65 | 0.000 | 2.712 @ — | land 11.30 stale | no | 1.056 | 0.271 @ 75 | land 7.70 blocked |
| 4 | map,pose | 0.05 | no | 1.172 | 0.063 @ 95 | cut 30.30 explorer | no | 1.172 | 0.059 @ 93 | land 23.20 blocked |
| 4 | map,pose | 0.1 | no | 1.172 | 0.072 @ 82 | cut 30.30 blocked | no | 1.172 | 0.067 @ 81 | land 11.60 blocked |
| 4 | map,pose | 0.15 | no | 0.551 | 1.894 @ — | land 19.10 blocked | no | 1.172 | 0.066 @ 76 | land 7.90 blocked |
| 4 | map,pose | 0.2 | no | 0.470 | 2.195 @ — | land 17.55 blocked | no | 1.172 | 0.079 @ 75 | land 7.70 blocked |
| 4 | map,pose | 0.25 | no | 0.083 | 2.581 @ — | land 17.10 blocked | no | 1.172 | 0.100 @ 75 | land 7.70 blocked |
| 4 | map,pose | 0.3 | yes 12.75 | 0.000 | 2.701 @ — | land 16.65 blocked | no | 1.172 | 0.091 @ 73 | land 7.65 blocked |
| 4 | map,pose | 0.35 | yes 11.45 | 0.000 | 2.702 @ — | land 15.90 blocked | no | 1.172 | 0.107 @ 73 | land 7.60 blocked |
| 4 | map,pose | 0.4 | yes 10.45 | 0.000 | 2.706 @ — | land 15.50 blocked | no | 1.172 | 0.122 @ 73 | land 7.60 blocked |
| 4 | map,pose | 0.45 | yes 9.65 | 0.000 | 2.698 @ — | land 15.20 blocked | no | 1.172 | 0.138 @ 73 | land 7.60 blocked |
| 4 | map,pose | 0.675 | yes 7.65 | 0.000 | 2.712 @ — | land 14.70 blocked | no | 1.170 | 0.145 @ 71 | land 7.50 blocked |

### 110 s limit

| Home | Arm | m/s | 1d917cd54 hit s | Min m | Drift m @ tick | End s | 81e0b7f2a hit s | Min m | Drift m @ tick | End s |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| 1 | real | 0.1 | no | 0.827 | 0.157 @ 100 | land 26.60 blocked | no | 1.172 | 0.133 @ 95 | land 11.85 blocked |
| 1 | real | 0.15 | no | 0.254 | 1.811 @ — | land 18.20 blocked | no | 1.172 | 0.145 @ 87 | land 9.10 blocked |
| 1 | real | 0.2 | yes 14.25 | 0.000 | 2.089 @ — | land 17.40 blocked | no | 1.172 | 0.156 @ 83 | land 8.60 blocked |
| 1 | real | 0.3 | yes 10.65 | 0.000 | 2.097 @ — | land 14.50 stale | no | 1.172 | 0.178 @ 79 | land 8.20 blocked |
| 1 | real | 0.45 | yes 8.35 | 0.000 | 2.106 @ — | land 11.90 stale | no | 1.172 | 0.225 @ 77 | land 8.00 blocked |
| 1 | map,pose | 0.1 | no | 0.726 | 0.076 @ 83 | land 45.00 blocked | no | 1.172 | 0.067 @ 81 | land 14.00 blocked |
| 1 | map,pose | 0.15 | yes 17.15 | 0.000 | 2.090 @ — | land 20.70 blocked | no | 1.172 | 0.074 @ 77 | land 8.95 blocked |
| 1 | map,pose | 0.2 | yes 13.70 | 0.000 | 2.091 @ — | land 18.80 blocked | no | 1.172 | 0.071 @ 74 | land 7.80 blocked |
| 1 | map,pose | 0.3 | yes 10.45 | 0.000 | 2.095 @ — | land 17.00 blocked | no | 1.172 | 0.092 @ 73 | land 7.55 blocked |
| 1 | map,pose | 0.45 | yes 8.25 | 0.000 | 2.099 @ — | land 16.30 blocked | no | 1.172 | 0.138 @ 73 | land 7.60 blocked |
| 4 | real | 0.1 | no | 1.140 | 0.161 @ 101 | land 20.05 blocked | no | 1.172 | 0.124 @ 93 | land 9.80 blocked |
| 4 | real | 0.15 | no | 0.551 | 1.784 @ — | land 18.60 blocked | no | 1.172 | 0.145 @ 87 | land 9.10 blocked |
| 4 | real | 0.2 | no | 0.558 | 2.050 @ — | land 17.00 blocked | no | 1.172 | 0.147 @ 82 | land 8.60 blocked |
| 4 | real | 0.3 | no | 0.040 | 2.619 @ — | land 15.55 blocked | no | 1.172 | 0.178 @ 79 | land 8.20 blocked |
| 4 | real | 0.45 | yes 9.65 | 0.000 | 2.698 @ — | land 13.55 stale | no | 1.172 | 0.224 @ 77 | land 7.95 blocked |
| 4 | map,pose | 0.1 | no | 1.020 | 0.072 @ 82 | land 36.20 blocked | no | 1.172 | 0.067 @ 81 | land 11.60 blocked |
| 4 | map,pose | 0.15 | no | 0.551 | 1.894 @ — | land 19.10 blocked | no | 1.172 | 0.066 @ 76 | land 7.90 blocked |
| 4 | map,pose | 0.2 | no | 0.470 | 2.195 @ — | land 17.55 blocked | no | 1.172 | 0.079 @ 75 | land 7.70 blocked |
| 4 | map,pose | 0.3 | yes 12.75 | 0.000 | 2.701 @ — | land 16.65 blocked | no | 1.172 | 0.091 @ 73 | land 7.65 blocked |
| 4 | map,pose | 0.45 | yes 9.65 | 0.000 | 2.698 @ — | land 15.20 blocked | no | 1.172 | 0.138 @ 73 | land 7.60 blocked |

To reproduce at `12ac77ab2`, run
`python3 tools/drone/e2e/drift_compare.py "$OUT" --fly new --seconds 30`
and repeat separately for each pairing of `old` or `new` with 30 or 110 s.
Then run the same script with only the output directory to compare the
finished folders. The old build for the measurements above was `2d7aa1cd4`.
The two failed attempts without complete outcomes were repeated from launch.
Only complete zero-exit flights are tabulated.

## Through touchdown with guards 1d917cd54 and 81e0b7f2a

These are simulations. The earlier flying-only injection stopped at the LAND
command and missed descent collisions. The current test follows the physical
aircraft until the skids reach the floor or the 30 s window ends. The same
test world continues integrating after a hit. Treat the **first** hit as a
failure. Subsequent displacement is a diagnostic of the unimpeded equations,
not a prediction of a crash trajectory.

Both builds use harness `809f7fc8e`, tracker `ea9853aa5`, explorer
`f66b93ba7`, simulator `f302b3e0a` with the `c1562c1e6` truth changes,
and landing matcher `829b2b1cb`. The temporary old-guard build also needs
the tracker's optional place-proof fields. Neither decision implementation
changed. Homes 1 and 4 use their own seeds and wall textures, realistic
readings, scan follow and no person answering landing prompts. The
`map,pose` ceiling is diagnostic. No flight here establishes a safe limit.

Each speed is a +X **residual**, after the aircraft's own compensation.
**Climb** starts at lift-off. **Hover** starts on the first flying step
after automatic climb. The full residual persists during descent. Perfect
horizontal landing hold is the untested best case and full drift the
untested worst case. The closed-room 12 cm/s guess awaits the hover and
descent [bench check](../../../docs/drone/BENCH.md#required-evidence-for-airflow).
The ordinary still-air control keeps the historical flying jitter.
In moving air the hold wave and jitter continue through climb and landing.
Climb has a seeded position and yaw bias, bounded nominally by 5 mm and
one degree. Gusts add (+34, 0, −12) cm/s for 0.65 s every 2 s with a
seeded phase. Even at zero steady speed the gust treatment contains wind.
All steady settings are within the 45 cm/s nominal allowance. At 12 cm/s
and above the **combined pulse** exceeds it. This compares the injected
terms, excluding jitter, wave and wall wash.

In the open-floor regression, 6 / 12 / 45 cm/s produced 0.540 / 1.072 /
3.999 m downwind in 9.02 s. Speed times time predicts 0.541 / 1.082 /
4.059 m. The old plant gave 0.215 / 0.443 / 1.694 m in 9.03 s.
The still-air trace of 903 integration steps matched byte for byte across
the change. Tests also passed for seeded repeatability, perfect landing
hold, the historical switch, delayed onset and collisions with a low
obstacle during climb and descent.

In the full tables **m** is horizontal pad displacement at touchdown or
cutoff, including commanded travel. **s** is airborne time. **Outside** means
a touchdown beyond the confirmed 1.31 m free radius even if nothing was hit.
An incomplete flight has no touchdown verdict. The swept hull checks walls
and furniture throughout. Phase is latched on the first contact at the 10 ms
integration step. Room and home coverage triples give reachable-v1 **3D /
coarse / close** percentages. A timeout is **no result** even when an
outcome file exists. The deadline covers the codec child, which can hang
in the Linux finish path.

**The current guard still hits obstacles during descent.** At steady
45 cm/s from lift-off, guard `81e0b7f2a` had three contacts in four flights
and all four touched down beyond 1.31 m. With the same steady residual
starting after hover, none of its four flights hit anything but all four
again landed outside. With steady wind from lift-off, both guards first
left the radius at 25 cm/s and first hit at 35 cm/s among the tested
speeds. The current guard's six completed steady 12 cm/s cases all landed
inside without contact. Two more at that speed timed out. With gusts
from lift-off, all four 12 cm/s landings were outside.

Of 256 attempts, three stopped at the 100 s deadline. Contact counts
use every completed process, including flights still airborne at cutoff.
Outside counts use **only** touchdowns. No first contact occurred on climb.
Coverage below is a mean over valid trials, including early landings and
cutoffs. The four current-guard zero-wind controls also matched the old
plant byte for byte in ticks, score poses and motion samples. All original
outcome fields matched after excluding the inventory record and added air
diagnostics.

| Guard | Onset | Gusts | Valid | Flying hits | Landing hits | Outside / down | Max displacement m | Room 3D % | Home 3D % |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1d917cd54 | Climb | No | 32 | 0 | 6 | 12 / 26 | 3.257 | 0.75 | 0.67 |
| 1d917cd54 | Climb | Yes | 31 | 2 | 7 | 23 / 31 | 3.999 | 1.64 | 1.44 |
| 1d917cd54 | Hover | No | 32 | 12 | 5 | 22 / 25 | 5.695 | 8.27 | 7.73 |
| 1d917cd54 | Hover | Yes | 32 | 17 | 6 | 25 / 28 | 6.714 | 8.48 | 8.16 |
| 81e0b7f2a | Climb | No | 31 | 0 | 4 | 12 / 27 | 2.870 | 0.00 | 0.00 |
| 81e0b7f2a | Climb | Yes | 32 | 0 | 9 | 24 / 32 | 3.582 | 0.03 | 0.02 |
| 81e0b7f2a | Hover | No | 31 | 0 | 0 | 6 / 27 | 1.838 | 0.00 | 0.00 |
| 81e0b7f2a | Hover | Yes | 32 | 0 | 2 | 12 / 32 | 2.276 | 0.00 | 0.00 |

### Through touchdown with guard 1d917cd54

| Guard 1d917cd54 · onset | Gust | cm/s | Home | Arm | First contact | Outside | m | s | Room % | Home % |
|---|---|---:|---:|---|---|---|---:|---:|---|---|
| climb | no | 0 | 1 | real | none | incomplete | 0.139 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 4 | real | none | incomplete | 0.085 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 1 | map,pose | none | incomplete | 0.213 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 4 | map,pose | none | incomplete | 0.180 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 1 | real | none | no | 0.899 | 24.07 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 4 | real | none | no | 0.726 | 17.20 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 1 | map,pose | none | incomplete | 0.350 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 4 | map,pose | none | incomplete | 0.577 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 1 | real | none | no | 0.870 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 4 | real | none | no | 0.870 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 1 | map,pose | none | no | 0.870 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 4 | map,pose | none | no | 0.870 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 1 | real | none | no | 1.088 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 4 | real | none | no | 1.086 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 1 | map,pose | none | no | 1.088 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 4 | map,pose | none | no | 1.086 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 1 | real | none | no | 1.233 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 4 | real | none | no | 1.230 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 1 | map,pose | none | no | 1.233 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 4 | map,pose | none | no | 1.230 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 1 | real | none | yes | 1.813 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 4 | real | none | yes | 1.807 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 1 | map,pose | none | yes | 1.813 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 4 | map,pose | none | yes | 1.807 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 35 | 1 | real | landing | yes | 2.538 | 7.40 | 0.54 / 0.00 / 0.00 | 0.40 / 0.00 / 0.00 |
| climb | no | 35 | 4 | real | none | yes | 2.528 | 7.36 | 0.83 / 0.00 / 0.00 | 0.83 / 0.00 / 0.00 |
| climb | no | 35 | 1 | map,pose | landing | yes | 2.538 | 7.40 | 0.54 / 0.00 / 0.00 | 0.40 / 0.00 / 0.00 |
| climb | no | 35 | 4 | map,pose | none | yes | 2.528 | 7.36 | 0.83 / 0.00 / 0.00 | 0.83 / 0.00 / 0.00 |
| climb | no | 45 | 1 | real | landing | yes | 3.257 | 7.40 | 4.43 / 2.73 / 0.00 | 3.30 / 2.11 / 0.00 |
| climb | no | 45 | 4 | real | landing | yes | 3.249 | 7.36 | 6.27 / 0.00 / 0.00 | 6.27 / 0.00 / 0.00 |
| climb | no | 45 | 1 | map,pose | landing | yes | 3.257 | 7.40 | 4.43 / 2.73 / 0.00 | 3.30 / 2.11 / 0.00 |
| climb | no | 45 | 4 | map,pose | landing | yes | 3.249 | 7.36 | 6.27 / 0.00 / 0.00 | 6.27 / 0.00 / 0.00 |
| climb | yes | 0 | 1 | real | none | no | 0.750 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 4 | real | none | no | 0.790 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 1 | map,pose | none | no | 0.750 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 4 | map,pose | none | no | 0.790 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 1 | real | none | no | 1.169 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 4 | real | none | no | 1.207 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 1 | map,pose | none | no | 1.169 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 4 | map,pose | none | no | 1.207 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 1 | real | none | yes | 1.597 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 4 | real | none | yes | 1.632 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 1 | map,pose | none | yes | 1.597 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 4 | map,pose | none | yes | 1.632 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 1 | real | none | yes | 1.812 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 4 | real | none | yes | 1.846 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 1 | map,pose | none | yes | 1.812 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 4 | map,pose | none | yes | 1.846 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 1 | real | none | yes | 1.956 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 4 | real | none | yes | 1.989 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 1 | map,pose | none | yes | 1.956 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 4 | map,pose | none | yes | 1.989 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 25 | 1 | real | landing | yes | 2.532 | 7.40 | 0.44 / 0.00 / 0.00 | 0.33 / 0.00 / 0.00 |
| climb | yes | 25 | 4 | real | none | yes | 2.562 | 7.36 | 2.66 / 0.00 / 0.00 | 2.66 / 0.00 / 0.00 |
| climb | yes | 25 | 1 | map,pose | landing | yes | 2.532 | 7.40 | 0.44 / 0.00 / 0.00 | 0.33 / 0.00 / 0.00 |
| climb | yes | 25 | 4 | map,pose | none | yes | 2.562 | 7.36 | 2.66 / 0.00 / 0.00 | 2.66 / 0.00 / 0.00 |
| climb | yes | 35 | 1 | real | landing | yes | 3.245 | 7.40 | 5.84 / 3.94 / 0.00 | 4.35 / 3.05 / 0.00 |
| climb | yes | 35 | 4 | real | no result timeout | — | — | — | — | — |
| climb | yes | 35 | 1 | map,pose | landing | yes | 3.245 | 7.40 | 5.84 / 3.94 / 0.00 | 4.35 / 3.05 / 0.00 |
| climb | yes | 35 | 4 | map,pose | landing | yes | 3.280 | 7.36 | 6.98 / 0.00 / 0.00 | 6.98 / 0.00 / 0.00 |
| climb | yes | 45 | 1 | real | flying | yes | 3.938 | 7.40 | 5.38 / 3.64 / 0.00 | 4.01 / 2.82 / 0.00 |
| climb | yes | 45 | 4 | real | landing | yes | 3.999 | 7.36 | 7.54 / 0.00 / 0.00 | 7.54 / 0.00 / 0.00 |
| climb | yes | 45 | 1 | map,pose | flying | yes | 3.938 | 7.40 | 5.38 / 3.64 / 0.00 | 4.01 / 2.82 / 0.00 |
| climb | yes | 45 | 4 | map,pose | landing | yes | 3.999 | 7.36 | 7.54 / 0.00 / 0.00 | 7.54 / 0.00 / 0.00 |
| hover | no | 0 | 1 | real | none | incomplete | 0.139 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 4 | real | none | incomplete | 0.085 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 1 | map,pose | none | incomplete | 0.213 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 4 | map,pose | none | incomplete | 0.180 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 1 | real | none | incomplete | 0.999 | 29.05 | 5.26 / 7.27 / 0.00 | 4.21 / 6.57 / 0.00 |
| hover | no | 6 | 4 | real | none | no | 0.662 | 20.83 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 1 | map,pose | none | incomplete | 0.318 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 4 | map,pose | none | incomplete | 0.303 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 1 | real | none | no | 0.904 | 16.65 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 4 | real | none | no | 0.902 | 16.48 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 1 | map,pose | landing | yes | 2.393 | 21.20 | 13.21 / 7.88 / 0.00 | 11.77 / 12.68 / 0.00 |
| hover | no | 12 | 4 | map,pose | none | yes | 2.076 | 19.16 | 9.00 / 0.00 / 0.00 | 9.00 / 0.00 / 0.00 |
| hover | no | 15 | 1 | real | landing | yes | 2.252 | 16.85 | 13.10 / 7.27 / 0.00 | 11.71 / 12.44 / 0.00 |
| hover | no | 15 | 4 | real | none | yes | 2.225 | 17.27 | 9.13 / 0.00 / 0.00 | 9.13 / 0.00 / 0.00 |
| hover | no | 15 | 1 | map,pose | flying | yes | 2.549 | 19.34 | 13.30 / 7.58 / 0.00 | 11.88 / 12.44 / 0.00 |
| hover | no | 15 | 4 | map,pose | none | yes | 2.337 | 17.74 | 9.44 / 0.00 / 0.00 | 9.44 / 0.00 / 0.00 |
| hover | no | 17 | 1 | real | landing | yes | 2.495 | 17.05 | 13.39 / 7.27 / 0.00 | 11.90 / 12.21 / 0.00 |
| hover | no | 17 | 4 | real | none | yes | 2.457 | 16.87 | 9.62 / 0.00 / 0.00 | 9.62 / 0.00 / 0.00 |
| hover | no | 17 | 1 | map,pose | flying | yes | 2.685 | 18.33 | 13.21 / 7.58 / 0.00 | 11.86 / 12.68 / 0.00 |
| hover | no | 17 | 4 | map,pose | none | yes | 2.448 | 16.48 | 9.62 / 0.00 / 0.00 | 9.62 / 0.00 / 0.00 |
| hover | no | 25 | 1 | real | flying | yes | 3.029 | 15.06 | 13.75 / 7.58 / 0.00 | 12.26 / 12.44 / 0.00 |
| hover | no | 25 | 4 | real | landing | yes | 3.165 | 15.02 | 10.49 / 0.00 / 0.00 | 10.49 / 0.00 / 0.00 |
| hover | no | 25 | 1 | map,pose | flying | yes | 3.531 | 16.32 | 13.30 / 7.27 / 0.00 | 11.93 / 11.97 / 0.00 |
| hover | no | 25 | 4 | map,pose | landing | yes | 3.338 | 15.74 | 10.74 / 0.00 / 0.00 | 10.74 / 0.00 / 0.00 |
| hover | no | 35 | 1 | real | flying | yes | 3.289 | 12.06 | 13.72 / 7.27 / 0.00 | 12.24 / 12.21 / 0.00 |
| hover | no | 35 | 4 | real | flying | yes | 3.798 | 13.39 | 10.83 / 0.00 / 0.00 | 10.83 / 0.00 / 0.00 |
| hover | no | 35 | 1 | map,pose | flying | yes | 4.822 | 16.02 | 13.45 / 7.27 / 0.00 | 11.90 / 12.21 / 0.00 |
| hover | no | 35 | 4 | map,pose | flying | yes | 4.214 | 14.56 | 10.83 / 0.00 / 0.00 | 10.83 / 0.00 / 0.00 |
| hover | no | 45 | 1 | real | flying | yes | 3.624 | 10.58 | 13.75 / 7.27 / 0.00 | 12.05 / 12.21 / 0.00 |
| hover | no | 45 | 4 | real | flying | yes | 4.397 | 12.27 | 10.83 / 0.00 / 0.00 | 10.83 / 0.00 / 0.00 |
| hover | no | 45 | 1 | map,pose | flying | yes | 5.695 | 14.96 | 13.72 / 7.27 / 0.00 | 12.17 / 11.97 / 0.00 |
| hover | no | 45 | 4 | map,pose | flying | yes | 5.150 | 13.84 | 10.83 / 0.00 / 0.00 | 10.83 / 0.00 / 0.00 |
| hover | yes | 0 | 1 | real | landing | yes | 2.456 | 26.34 | 8.38 / 4.85 / 0.00 | 7.26 / 8.69 / 0.00 |
| hover | yes | 0 | 4 | real | none | no | 0.959 | 16.97 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 1 | map,pose | none | incomplete | 0.151 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 4 | map,pose | none | incomplete | 0.417 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 1 | real | none | no | 1.064 | 9.18 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 4 | real | none | no | 1.107 | 9.15 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 1 | map,pose | none | incomplete | 0.372 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 4 | map,pose | none | incomplete | 0.672 | 29.05 | 0.15 / 1.24 / 1.24 | 0.15 / 1.24 / 1.24 |
| hover | yes | 12 | 1 | real | flying | yes | 3.194 | 16.17 | 11.63 / 7.27 / 0.00 | 11.42 / 12.91 / 0.00 |
| hover | yes | 12 | 4 | real | none | yes | 1.329 | 8.19 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 12 | 1 | map,pose | flying | yes | 3.733 | 18.13 | 12.15 / 7.27 / 0.00 | 11.78 / 12.91 / 0.00 |
| hover | yes | 12 | 4 | map,pose | landing | yes | 3.320 | 16.57 | 9.78 / 0.00 / 0.00 | 9.78 / 0.00 / 0.00 |
| hover | yes | 15 | 1 | real | flying | yes | 3.175 | 15.37 | 12.30 / 7.58 / 0.00 | 11.92 / 13.15 / 0.00 |
| hover | yes | 15 | 4 | real | none | yes | 2.582 | 12.27 | 8.13 / 0.00 / 0.00 | 8.13 / 0.00 / 0.00 |
| hover | yes | 15 | 1 | map,pose | flying | yes | 3.707 | 16.56 | 12.11 / 7.27 / 0.00 | 11.73 / 12.68 / 0.00 |
| hover | yes | 15 | 4 | map,pose | flying | yes | 3.618 | 16.57 | 10.05 / 0.00 / 0.00 | 10.05 / 0.00 / 0.00 |
| hover | yes | 17 | 1 | real | flying | yes | 3.349 | 14.85 | 12.74 / 7.27 / 0.00 | 12.20 / 12.68 / 0.00 |
| hover | yes | 17 | 4 | real | landing | yes | 2.995 | 13.29 | 9.40 / 0.00 / 0.00 | 9.40 / 0.00 / 0.00 |
| hover | yes | 17 | 1 | map,pose | flying | yes | 4.141 | 16.46 | 13.15 / 7.58 / 0.00 | 12.46 / 13.15 / 0.00 |
| hover | yes | 17 | 4 | map,pose | flying | yes | 3.742 | 16.19 | 10.18 / 0.00 / 0.00 | 10.18 / 0.00 / 0.00 |
| hover | yes | 25 | 1 | real | flying | yes | 3.626 | 12.71 | 13.28 / 7.27 / 0.00 | 12.48 / 12.44 / 0.00 |
| hover | yes | 25 | 4 | real | landing | yes | 3.362 | 11.92 | 9.93 / 0.00 / 0.00 | 9.93 / 0.00 / 0.00 |
| hover | yes | 25 | 1 | map,pose | flying | yes | 5.119 | 16.31 | 13.19 / 7.27 / 0.00 | 12.44 / 12.68 / 0.00 |
| hover | yes | 25 | 4 | map,pose | flying | yes | 4.432 | 14.66 | 10.36 / 0.00 / 0.00 | 10.36 / 0.00 / 0.00 |
| hover | yes | 35 | 1 | real | flying | yes | 3.879 | 11.09 | 13.43 / 7.27 / 0.00 | 12.28 / 12.44 / 0.00 |
| hover | yes | 35 | 4 | real | landing | yes | 3.919 | 11.00 | 10.09 / 0.00 / 0.00 | 10.09 / 0.00 / 0.00 |
| hover | yes | 35 | 1 | map,pose | flying | yes | 5.584 | 14.60 | 13.43 / 7.27 / 0.00 | 12.28 / 12.44 / 0.00 |
| hover | yes | 35 | 4 | map,pose | flying | yes | 5.641 | 14.61 | 10.33 / 0.00 / 0.00 | 10.33 / 0.00 / 0.00 |
| hover | yes | 45 | 1 | real | flying | yes | 4.185 | 9.96 | 13.44 / 7.58 / 0.00 | 12.16 / 12.91 / 0.00 |
| hover | yes | 45 | 4 | real | landing | yes | 3.885 | 9.48 | 9.78 / 0.00 / 0.00 | 9.78 / 0.00 / 0.00 |
| hover | yes | 45 | 1 | map,pose | flying | yes | 6.714 | 14.31 | 13.44 / 7.58 / 0.00 | 12.16 / 12.91 / 0.00 |
| hover | yes | 45 | 4 | map,pose | flying | yes | 6.208 | 13.69 | 10.49 / 0.00 / 0.00 | 10.49 / 0.00 / 0.00 |

### Through touchdown with guard 81e0b7f2a

| Guard 81e0b7f2a · onset | Gust | cm/s | Home | Arm | First contact | Outside | m | s | Room % | Home % |
|---|---|---:|---:|---|---|---|---:|---:|---|---|
| climb | no | 0 | 1 | real | none | incomplete | 0.139 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 4 | real | none | incomplete | 0.085 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 1 | map,pose | none | incomplete | 0.203 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 0 | 4 | map,pose | none | incomplete | 0.180 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 1 | real | none | no | 0.661 | 21.57 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 4 | real | none | no | 0.372 | 9.80 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 1 | map,pose | none | no | 0.398 | 20.61 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 6 | 4 | map,pose | none | no | 0.368 | 15.58 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 1 | real | none | no | 0.870 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 4 | real | none | no | 0.870 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 12 | 1 | map,pose | no result timeout | — | — | — | — | — |
| climb | no | 12 | 4 | map,pose | none | no | 0.755 | 6.44 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 1 | real | none | no | 1.088 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 4 | real | none | no | 1.064 | 7.22 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 1 | map,pose | none | no | 0.922 | 6.34 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 15 | 4 | map,pose | none | no | 0.928 | 6.34 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 1 | real | none | no | 1.191 | 7.16 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 4 | real | none | no | 1.206 | 7.22 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 1 | map,pose | none | no | 1.026 | 6.23 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 17 | 4 | map,pose | none | no | 1.052 | 6.34 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 1 | real | none | yes | 1.690 | 6.92 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 4 | real | none | yes | 1.672 | 6.83 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 1 | map,pose | none | yes | 1.487 | 6.13 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 25 | 4 | map,pose | none | yes | 1.522 | 6.24 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 35 | 1 | real | landing | yes | 2.263 | 6.63 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 35 | 4 | real | none | yes | 2.237 | 6.54 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 35 | 1 | map,pose | none | yes | 2.049 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 35 | 4 | map,pose | none | yes | 2.039 | 5.98 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 45 | 1 | real | landing | yes | 2.870 | 6.54 | 0.10 / 0.00 / 0.00 | 0.07 / 0.00 / 0.00 |
| climb | no | 45 | 4 | real | landing | yes | 2.830 | 6.44 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 45 | 1 | map,pose | landing | yes | 2.615 | 5.98 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | no | 45 | 4 | map,pose | none | yes | 2.644 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 1 | real | none | no | 0.750 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 4 | real | none | no | 0.790 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 1 | map,pose | none | no | 0.750 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 0 | 4 | map,pose | none | no | 0.657 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 1 | real | none | no | 1.169 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 4 | real | none | no | 1.207 | 7.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 1 | map,pose | none | no | 1.169 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 6 | 4 | map,pose | none | no | 0.998 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 1 | real | none | yes | 1.597 | 7.40 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 4 | real | none | yes | 1.578 | 6.93 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 1 | map,pose | none | yes | 1.337 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 12 | 4 | map,pose | none | yes | 1.345 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 1 | real | none | yes | 1.783 | 7.21 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 4 | real | none | yes | 1.809 | 7.12 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 1 | map,pose | none | yes | 1.512 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 15 | 4 | map,pose | none | yes | 1.549 | 6.09 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 1 | real | none | yes | 1.898 | 7.07 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 4 | real | none | yes | 1.913 | 6.93 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 1 | map,pose | none | yes | 1.628 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 17 | 4 | map,pose | none | yes | 1.667 | 6.09 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 25 | 1 | real | landing | yes | 2.410 | 6.92 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 25 | 4 | real | none | yes | 2.314 | 6.44 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 25 | 1 | map,pose | landing | yes | 2.155 | 6.13 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 25 | 4 | map,pose | none | yes | 2.104 | 6.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 35 | 1 | real | landing | yes | 3.015 | 6.73 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 35 | 4 | real | landing | yes | 2.893 | 6.34 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 35 | 1 | map,pose | landing | yes | 2.751 | 6.13 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 35 | 4 | map,pose | none | yes | 2.622 | 5.93 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 45 | 1 | real | landing | yes | 3.582 | 6.54 | 0.92 / 0.00 / 0.00 | 0.69 / 0.00 / 0.00 |
| climb | yes | 45 | 4 | real | landing | yes | 3.510 | 6.34 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 45 | 1 | map,pose | landing | yes | 3.181 | 5.92 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| climb | yes | 45 | 4 | map,pose | landing | yes | 3.199 | 5.93 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 1 | real | none | incomplete | 0.139 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 4 | real | none | incomplete | 0.085 | 29.00 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 1 | map,pose | none | incomplete | 0.203 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 0 | 4 | map,pose | none | incomplete | 0.180 | 29.05 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 1 | real | none | no | 0.559 | 22.77 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 4 | real | none | no | 0.240 | 10.38 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 1 | map,pose | none | no | 0.290 | 22.67 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 6 | 4 | map,pose | none | no | 0.241 | 17.22 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 1 | real | none | no | 0.490 | 8.33 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 4 | real | none | no | 0.496 | 8.09 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 1 | map,pose | none | no | 0.466 | 10.22 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 12 | 4 | map,pose | no result timeout | — | — | — | — | — |
| hover | no | 15 | 1 | real | none | no | 0.607 | 7.77 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 15 | 4 | real | none | no | 0.616 | 7.73 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 15 | 1 | map,pose | none | no | 0.585 | 7.61 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 15 | 4 | map,pose | none | no | 0.570 | 6.55 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 17 | 1 | real | none | no | 0.685 | 7.61 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 17 | 4 | real | none | no | 0.692 | 7.43 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 17 | 1 | map,pose | none | no | 0.649 | 6.55 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 17 | 4 | map,pose | none | no | 0.647 | 6.55 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 25 | 1 | real | none | no | 1.029 | 7.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 25 | 4 | real | none | no | 1.007 | 6.89 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 25 | 1 | map,pose | none | no | 0.929 | 6.30 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 25 | 4 | map,pose | none | no | 0.940 | 6.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 35 | 1 | real | none | yes | 1.459 | 6.84 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 35 | 4 | real | none | yes | 1.431 | 6.75 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 35 | 1 | map,pose | none | no | 1.301 | 6.30 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 35 | 4 | map,pose | none | no | 1.304 | 6.30 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 45 | 1 | real | none | yes | 1.830 | 6.64 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 45 | 4 | real | none | yes | 1.838 | 6.65 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 45 | 1 | map,pose | none | yes | 1.669 | 6.25 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | no | 45 | 4 | map,pose | none | yes | 1.677 | 6.25 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 1 | real | none | no | 0.456 | 9.38 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 4 | real | none | no | 0.499 | 8.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 1 | map,pose | none | no | 0.412 | 7.52 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 0 | 4 | map,pose | none | no | 0.423 | 7.58 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 1 | real | none | no | 0.742 | 7.77 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 4 | real | none | no | 0.770 | 7.83 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 1 | map,pose | none | no | 0.649 | 7.61 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 6 | 4 | map,pose | none | no | 0.651 | 7.58 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 12 | 1 | real | none | no | 0.959 | 7.52 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 12 | 4 | real | none | no | 0.961 | 7.63 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 12 | 1 | map,pose | none | no | 0.891 | 7.42 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 12 | 4 | map,pose | none | no | 0.901 | 7.43 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 15 | 1 | real | none | no | 1.083 | 7.52 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 15 | 4 | real | none | no | 1.081 | 7.53 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 15 | 1 | map,pose | none | no | 1.018 | 7.27 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 15 | 4 | map,pose | none | no | 1.009 | 6.41 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 17 | 1 | real | none | no | 1.163 | 7.42 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 17 | 4 | real | none | no | 1.164 | 7.43 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 17 | 1 | map,pose | none | no | 1.100 | 6.55 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 17 | 4 | map,pose | none | no | 1.082 | 6.41 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 25 | 1 | real | none | yes | 1.488 | 7.03 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 25 | 4 | real | none | yes | 1.471 | 6.94 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 25 | 1 | map,pose | none | yes | 1.363 | 6.30 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 25 | 4 | map,pose | none | yes | 1.369 | 6.36 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 35 | 1 | real | none | yes | 1.907 | 6.84 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 35 | 4 | real | none | yes | 1.866 | 6.65 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 35 | 1 | map,pose | none | yes | 1.733 | 6.30 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 35 | 4 | map,pose | none | yes | 1.707 | 6.25 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 45 | 1 | real | landing | yes | 2.276 | 6.64 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 45 | 4 | real | none | yes | 2.258 | 6.55 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 45 | 1 | map,pose | landing | yes | 2.093 | 6.25 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |
| hover | yes | 45 | 4 | map,pose | none | yes | 2.093 | 6.25 | 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 0.00 |

## Why homes 4 demanded LAND at 8 s · guard 81e0b7f2a

I replayed `new/climb/0/6/real/homes-4` with the original guard,
tracker `ea9853aa5`, explorer `f66b93ba7`, seed 4, own walls, follow
scan, no landing helper and realistic readings. The wind was +X 6 cm/s
from take-off, no gusts. Use `legacy_picture=1` for this archived camera.
The replay exited 0. **All 217 saved ticks matched byte for byte** after
removing just the added `charge` member. The first 157 lines through LAND
have saved SHA-256 `df94afb4efc12a3abb4bb1786c4dc567fdd88f5dd2b6131c11e1877ebda9776f`.

* At 3.550 s the guard accepted a 0.12062 m horizontal camera-to-launch
  gap within 0.21408 m. Its blind charge was zero. That gap does not enter
  the later sum. True horizontal distance from launch at LAND was 0.199 m.
* The longer descent check first stayed tight from 7.500 s. Tick 155
  (8.000 s) still steered. Tick 156 (8.050 s, pose stamp 8.007 s)
  latched `blocked` with `roomEmergency` true after the half-second wait.
  The 0.5 m steering allowance still had room.
* Controller drift credit outstanding and paid were both zero. The
  horizontal uncertainty was max(0.21537 m blind steering, 0 m place
  limit). The wide box half-width was 0.20688 m body radius + 0.08000 m
  margin + 0.09347 m place error + 0.21537 m unseen = **0.59571 m**.
* The guard inferred +X drift of 0.11265 m/s from the position history.
  Its final check needed 0.11265 × (0.043 s fix age + 0.1 s wait + 1.5 s
  LAND start + 1.31739 m depth / 0.25 m/s) = **0.77870 m**. The mission
  boundary allowed it. The maps gave **0.64000 m** at the initial height,
  a 0.13870 m shortfall. Removing only the unseen margin in the shadow
  check gave a 0.38035 m half-width and the full requested travel, including
  clear lower slices. This isolates the effect of the steering charge on
  this check. It says nothing about the safety of reducing that margin.

Set `SORTIE_CHARGE=1` for the harness process to add the per-tick record.
The observer reads post-decision state by reflection. It reconstructs the
computed drift and, on a room emergency, the short descent test on the
same maps. Those equations are pinned to `81e0b7f2a`. Missing state on
other guards can leave fields absent. No diagnostic is sent to the pilot.
Run `python3 tools/drone/e2e/charge_replay.py SAVED REPLAY` to check all
original JSON fields through the first LAND and print the prefix hash.

### Repeating the through-touchdown comparison

From the repository root with the local flight environment installed, use
`apps/api/.venv/bin/python tools/drone/e2e/draught_replay.py ~/.cache/drone-scan/out/f/guard-REV --guard REV`
(replace both REVs with the guard commit). This command takes the compile
queue itself, one 1,140 s slice at a time, four pilots at most and 100 s
per flight. Run the identical command to resume. Use a clean checkout and
a fresh output directory for each revision. For a five-case check use
`--guard 81e0b7f2a --dry` in a separate directory.

`through-archive.jsonl` is the exact numerical archive from 809f7fc8e,
including all three timeouts. Both historical guards have the same 128
seeded inputs. The 256 rows of `comparison.md` therefore reuse one new
flight per pair. The contact list counts distinct candidates. A stopped
attempt has no result, gets no credit and can be rerun. The legacy picture
model, tracker ea9853aa5, explorer f66b93ba7, ground 829b2b1cb and simulator
f302b3e0a stay fixed. Dry comparison checks every unrounded outcome field
except the source revision identifiers and retrospective warning.

`landings.json` preserves first demand and land commands per case with the
last accepted launch gap, camera estimate and bound, proof position and
error, blind and place allowance, seen and proved drift, hull half extents,
horizontal radius and wide radius. Lengths are metres, drift velocity is
m/s. The optional reflection fields depend on guard layout. Missing means
unavailable. The computed drift and sweep shadow the 81e0b7f2a formulas.
Check those formulas on a new guard before interpreting them. Later
non-refundable steering and pending leap gaps are included when present.
