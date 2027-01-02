# Cloud checks of the joined guard

Simulation only. Full clone, Swift 6.2. From `apps/ios/Modules/DroneKit`.

```bash
F='rounded|box|cameraLoss|climbDisagreement|repeatedLoss|failedHold|sustainedDrift|landing|Landing|Pad|review|Honest|cameraTravel|joined|confirmationOnly|appDefaultGuard|hardwareStays|lossProof|lostBudget|seven|thirdD_wind|thirdA_sway|levelCamera|holdPlace|holdRoom|provedDrift|flownAir|survivor|personClear|landSent|holdBelow|seenDrift|place|slowSum|doubt|drift|refusedStep|wayBack|everyWait|leap|liftOff|lowHover|steps'
swift test --jobs 4 --no-parallel -c release --scratch-path .swift-scratch/cloud --filter "$F"                          # focused
swift test --jobs 4 --no-parallel -c release --scratch-path .swift-scratch/cloud                                        # whole suite
DRONE_ATTACKS=1 swift test --jobs 4 --no-parallel -c release \
  --scratch-path .swift-scratch/attacks --filter 'land[A-P]_|third[A-F]_|fourth_|four[A-G]_|five[ABC]_|seven[A-D]_|eight[A-E]_|nine[A-V]_|ten[A-M]_' # attacks
bash Experiments/mutations/run.sh                                        # mutations, one process per core
pip install av numpy && bash Experiments/gate_cloud.sh HEAD              # the gate
```

Use release builds: the long flights take tens of minutes in a debug build.

The attacks print numbers and mostly do not fail by themselves: keep the log.
In the lines 3A, LAND −1 means none in 20 minutes.
