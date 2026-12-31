# First veto in the original unseen set

Of 1080 re-encoded controls, 36 RMS values and 2 verdicts differed.
Use the original verdict and its measured residual for each disagreement.

| Group | N | Clear | Resolution | Coverage | Depth | Registration | Reference FOV | Exposure | Texture | Residual | Line | Boundary | Input |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Clean | 720 | 65 | 108 | 264 | 0 | 84 | 48 | 0 | 64 | 86 | 1 | 0 | 0 |
| 0.3 m | 144 | 0 | 0 | 144 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 0.5 m | 144 | 0 | 0 | 120 | 0 | 0 | 24 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1.0 m | 144 | 29 | 0 | 0 | 0 | 44 | 12 | 0 | 30 | 28 | 1 | 0 | 0 |
| 1.2 m | 144 | 33 | 0 | 0 | 0 | 32 | 12 | 0 | 28 | 39 | 0 | 0 | 0 |
| 2.0 m | 144 | 3 | 108 | 0 | 0 | 8 | 0 | 0 | 6 | 19 | 0 | 0 | 0 |
| carpet | 120 | 16 | 18 | 44 | 0 | 6 | 8 | 0 | 4 | 24 | 0 | 0 | 0 |
| grass | 120 | 14 | 18 | 44 | 0 | 7 | 8 | 0 | 0 | 29 | 0 | 0 | 0 |
| plain | 120 | 0 | 18 | 44 | 0 | 50 | 8 | 0 | 0 | 0 | 0 | 0 | 0 |
| soil | 120 | 16 | 18 | 44 | 0 | 6 | 8 | 0 | 8 | 20 | 0 | 0 | 0 |
| tiles | 120 | 0 | 18 | 44 | 0 | 9 | 8 | 0 | 41 | 0 | 0 | 0 | 0 |
| wood | 120 | 19 | 18 | 44 | 0 | 6 | 8 | 0 | 11 | 13 | 1 | 0 | 0 |
| -45° | 180 | 17 | 36 | 72 | 0 | 12 | 12 | 0 | 8 | 22 | 1 | 0 | 0 |
| -50° | 180 | 17 | 36 | 72 | 0 | 20 | 12 | 0 | 8 | 15 | 0 | 0 | 0 |
| -55° | 180 | 17 | 36 | 48 | 0 | 32 | 24 | 0 | 8 | 15 | 0 | 0 | 0 |
| -85° | 180 | 14 | 0 | 72 | 0 | 20 | 0 | 0 | 40 | 34 | 0 | 0 | 0 |
| Down vs down | 180 | 14 | 0 | 72 | 0 | 20 | 0 | 0 | 40 | 34 | 0 | 0 | 0 |
| Approach vs down | 360 | 3 | 72 | 132 | 0 | 52 | 36 | 0 | 12 | 52 | 1 | 0 | 0 |
| Approach vs approach | 180 | 48 | 36 | 60 | 0 | 12 | 12 | 0 | 12 | 0 | 0 | 0 | 0 |
| Own shadow | 360 | 0 | 54 | 132 | 0 | 51 | 24 | 4 | 25 | 70 | 0 | 0 | 0 |

Each count gives the first veto in the comparison, so rows sum to N.
The replay checks all verdicts and scene identifiers against the archived run.
Coverage is clipping of the live square. Reference FOV includes the margin
for aligning the earlier picture. Registration includes a search beyond
the allowed window or competing matches. Residual includes RMS, peak or
area differences after alignment. Boundary and input are the Swift output
and input checks. Compare the reference rows to see the effect of angle.
These are associations. Neither angle nor a lighting change can be inferred
from a large residual alone.

Ordinary clean repeats have no injected light change or drone shadow. The
last row gives separate drone shadow controls. Untextured regions can already
fail registration before the local texture test runs.

Of 29 shadow cases with two clean passes, 29 were refused.
