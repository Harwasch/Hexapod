# Simulated people, short Linux checks

**Simulated DroneTracker · position easier than real**

Each scenario flew once at harness `594a12eeb`, simulator `4fa974f85`, guard
`1d917cd54`, tracker `165ab6ec4`, explorer `f66b93ba7`, ground `829b2b1cb`,
realistic readings, own walls, dark thin objects, follow and yes:4. All took off.
These are short prefixes with no touchdown test. Gaps are from hull to body.
Moving means over 0.05 m/s. False free is the longest continuous overlap of a
body part with one open cell, including preflight. Spin vertices belong to
person or dog surfaces. The pinned guard published no person checks.

| Scenario | Seed | Prefix s | Moving m | Stopped m |    Contact s | Longest false free s | Spin vertices |
| -------- | ---: | -------: | -------: | --------: | -----------: | -------------------: | ------------: |
| empty    |    8 |        6 |        — |         — |            — |                 0.00 |             0 |
| sitting  |    9 |        9 |   1.2704 |    1.2704 |            — |                 4.65 |          2212 |
| standing |    1 |        8 |   1.3437 |    1.3338 |            — |                 8.05 |          4125 |
| past     |   11 |       14 |   1.3066 |    0.8530 |            — |                 6.55 |          2997 |
| rise     |   10 |       16 |   1.2387 |    0.9364 |            — |                 9.00 |          2509 |
| door     |    2 |       14 |   4.2451 |    0.2668 |            — |                 6.75 |           139 |
| behind   |    7 |       12 |   1.3142 |    0.0000 | 9.732 person |                 1.80 |          3736 |
| side     |   12 |       13 |   0.0000 |    0.0000 | 4.823 person |                 8.55 |          3380 |
| below    |   13 |       14 |   0.9988 |    0.1068 |            — |                 6.50 |          1082 |
| child    |   14 |       13 |   1.3767 |    0.9201 |            — |                 3.35 |          1135 |
| run      |    6 |       11 |   1.3118 |    0.8330 |            — |                 5.95 |          1067 |
| sit-down |    3 |       15 |   1.1309 |    0.3376 |            — |                 7.40 |          3922 |
| two      |    4 |       12 |   1.2804 |    0.0000 | 6.097 person |                 6.40 |          6750 |
| dog      |   15 |       14 |   0.7099 |    0.7131 |            — |                 7.35 |           981 |

All three contacts began while the drone was stopped. The side contact
continued as the speed crossed 0.05 m/s. First airborne visibility was after
contact for behind (11.05 s) and side (4.85 s). The child below and the dog
never appeared in the airborne picture. The sit-down subject occupied 44 cells
proved open before walking. In a separate no-stick hover test a rear walker
hit at 7.395 s, closing at 0.3105 m/s with the drone moving at 0.0135 m/s.

The six decoded frames under `~/.cache/drone-scan/out/f/people/` use the
scenario and zero-based exposure index as their names. In `door-030.png`
and `door-054.png` the feet meet the floor and the 1.76 m adult fits beneath
the lintel with a raised arm. `standing-036.png` shows the light shirt against
similar plaster, `past-055.png` a close crossing, `sitting-020.png` the bent
legs and `child-055.png` a partly cropped child. Scale is plausible, but the
box limbs, featureless heads and lack of shadows are conspicuous. Nothing here
measures recognition on a real person.

The 4 s home 5 off control lifted at 1.40 s. Compared with harness `a0455c739`
and simulator `ac443f9dc`, all 14 result files including archived video were
byte-identical. Only the process log was excluded. Matching SHA-256 digests
from `hashes.json` include

- `ticks.jsonl` `0e6aebf90ecce0f208b58c4c2430db6ac958d37eef64157aaf743df10355dab6`
- `camera.hevc` `9fed7c9341920da46d533ab1593c10c8616e1fee4183ea5244945ab8a3e72b18`
