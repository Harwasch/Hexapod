# Simulated Neo 2

The test peer binds IPv4 loopback only. It treats port 9004 as GATT and port 9003 as the aircraft datalink.
The Python peer is independent of both the Swift codecs and the upstream Python packages.
The Linux debug test uses an internal simulator initializer. The production initializer has no proof,
lens calibration or stick calibration. No fixture, environment variable or preference changes that profile.

From the worktree root, run the unit suite and then the isolated socket tests.

```sh
bin="$HOME/.cache/drone-scan/bin"
"$bin/compile" swift test --package-path apps/ios/Modules/DroneKit --jobs 2 --disable-sandbox \
  --no-parallel --scratch-path "$PWD/.swift-scratch/DroneKit"
"$bin/compile" "$bin/jail" python3 /repo/tools/drone/fake_neo2/exercise.py
```

Pass one or more names to the second command to isolate a flight. Each gets a new aircraft and socket pair.
The harness checks touchdown at both endpoints. A missing test binary, skipped test or missing fault fails the run.

| Case      | Behavior                                                                            |
| --------- | ----------------------------------------------------------------------------------- |
| clean     | Button, join, service selection, video, take-off, pitch, motion, recording and Stop |
| loss      | Seed 937, 8% downlink loss, up to 35 ms jitter and 25% extra delay for reordering   |
| stall     | Acknowledges LAND without descending until the guard escalates                      |
| battery   | Critical power without further flying motion reports                                |
| confirm   | Mode 12 waits for an explicit FC03/53 confirmation                                  |
| protected | Mode 12 stalls without a confirmation request                                       |
| reconnect | Link goes silent, aircraft coasts and a new session must recover landing only       |
| frozen    | Gauge stays high while simulated energy decreases                                   |
| ground    | One false motor-off sample during recording                                         |
| suspend   | Both watchdogs stop for 3.5 seconds while the peer keeps simulating flight          |

`chart.hevc` is six original 96×64 synthetic test-chart frames (testsrc2, 10 fps, HEVC Annex B, all intra,
AUD and repeated headers). The peer loops the stream in 600-byte chunks. For local experiments,
`aircraft.py --video path.hevc` accepts a short replacement up to 1 MiB. This peer simulates state
and protocol behavior only. It does not model a physical camera or establish real-world speed,
obstacle response, pairing compatibility or firmware failsafes.

## Reference bytes

`golden.py` uses the MIT client inside the jail. It uses invented identifiers and synthetic payloads.
Regenerate into the cache and compare with the committed source fixture.

```sh
bin="$HOME/.cache/drone-scan/bin"
out="$HOME/.cache/drone-scan/out/a"
"$bin/compile" "$bin/jail" python3 /repo/tools/drone/fake_neo2/golden.py > "$out/golden"
diff -u apps/ios/Modules/DroneKit/Tests/DroneKitTests/Golden.swift "$out/golden"
```

See `apps/ios/Modules/DroneKit/THIRD_PARTY_NOTICES` for attribution.
