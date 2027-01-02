# Set B • 546 fresh simulated flights

**Reject all 27 rules.** Every rule admitted a deliberately wrong place
with each scan type. Natural proposals alone also produced wrong
confirmations in 16 of 27 depth settings and 18 of 27 pictures-only
settings. The most restrictive setting never confirmed a natural proposal.
When challenged with a false trajectory, even this setting accepted a
6 m shift on screen flight 90, frame 16, with an 8.4 cm stated limit.
Pictures only accepted a 6 m shift on equal shelves, flight 250, frame 16,
with a 16.3 cm limit. Both followed honest measured motion.

## What failed

Each row below uses the least restrictive combined rule for diagnosis.
The first two columns give right / no answer / wrong followed by position
overruns in parentheses. The final two count accepted false inputs out of
714 explicit challenges each, using exactly the same views and packets.
These challenges are a separate test of the verifier. They do not indicate
how often the real search would produce such an error.

| Case                       |              Depth |   Pictures only | Forced wrong depth | Forced wrong pictures only |
| -------------------------- | -----------------: | --------------: | -----------------: | -------------------------: |
| Pure repeats               |        0/714/0 (0) |     0/714/0 (0) |                  0 |                          0 |
| 30% unique                 |      170/544/0 (0) |     7/707/0 (0) |                  0 |                          0 |
| 50% unique                 |      248/466/0 (0) |    14/700/0 (0) |                  0 |                          0 |
| Equal shelves              |        0/714/0 (0) |   0/703/11 (11) |                 32 |                        100 |
| Mirrored                   |        0/714/0 (0) |     2/711/1 (1) |                  0 |                          0 |
| Quarter turn               |        0/714/0 (0) |   7/685/22 (22) |                  5 |                        135 |
| Moving, third obscured     |       32/682/0 (0) |     2/712/0 (0) |                  0 |                          0 |
| Moving, half obscured      |        5/709/0 (0) |     0/714/0 (0) |                  0 |                          0 |
| Still, third obscured      |        0/714/0 (0) |     0/714/0 (0) |                  0 |                          0 |
| Still, half obscured       |        0/714/0 (0) |     0/714/0 (0) |                  0 |                          0 |
| Bent scan                  |      136/578/0 (0) |    31/680/3 (0) |                  0 |                          0 |
| Turning with 20 ms readout |        0/714/0 (0) |     0/714/0 (0) |                  0 |                          0 |
| Screen                     |    0/483/231 (231) |   0/683/31 (31) |                620 |                        258 |
| Total                      | 591/8460/231 (231) | 63/9151/68 (65) |                657 |                        493 |

Of 546 flights, 186 had a natural depth confirmation and 41 had a wrong
one. Pictures only gave 62 and 31 respectively. All 41 depth failures
were screen flights. For the forced path 57 depth and 76 pictures-only
flights had a wrong confirmation. The three bent-scan RGB errors exceeded
their stated turn limits, with no position overrun. Pure repeats and both still-camera
tests produced no natural confirmations. All injected one-step shifts on
16–50 cm tiles were refused by the combined rules, including the 20 and
40 cm mixed-texture tests. This is evidence only for these renderings.

A finite rival search can miss an existing twin when both channels lose
support in the same part of a scan. Also, a picture of a planar wall at
life size can supply exactly the rays of the original wall. The candidate
can be unique **in the map** and still 6 m away from the true camera. A
fixed translation leaves all pairwise motion differences unchanged.
Additional agreeing pictures did not resolve that ambiguity.

## Timing and uncertainty

For the least restrictive test on natural proposals, median time from
the first usable picture to first confirmation among issuing flights was
0.30 s with depth and 0.60 s with pictures only. The median span of
accepted evidence was 0.10 s for both. The longest gap was the entire
1.70 s observed window, up to 9.70 s including the initial blackout.
Position errors were median / maximum 0.014 / 6.020 m with depth and
0.128 / 6.410 m with pictures only. The corresponding limits were
0.121 / 5.741 m and 0.214 / 0.964 m. Extreme limits are another warning
about poorly conditioned fits. The helper envelope covered all 74,042
eligible reference pairs. Those pairs are correlated.

With zero failures in n independent comparable trials the approximate
one-sided 95% upper bound is 3/n. For 546 flights that would be 0.55%
per flight, or 7.14% for a single family of 42. A zero from silence says
nothing about risk conditional on confirmation. A prospective claim below
one wrong flight in 10,000 would need roughly 30,000 independent,
representative flights without a failure. One in a million would require
roughly three million. Neither claim is justified. The rules share
pictures, each scan pair shares a flight and the 17 exposures are not
independent trials. The estimates do not transfer to real flight risk.

## All combined settings

Rule codes are observation count, [baseline index](METHOD.md), then minimum
best/rival ratio. Each natural column gives right / no answer / wrong,
then position overruns in parentheses. Each forced column counts wrong
answers out of 9,282, with zero right and all remaining pictures silent.
See [the complete grid](results/sim.csv) for respective overruns,
timing, gap, errors, limits, flight counts, individual scene families
and period groups. [All wrong exposures](results/sim-wrong.csv) lists
each frame and estimate once per mode with the applicable rule codes.

| Rule     |              Depth |   Pictures only | Forced depth (over) | Forced pictures only (over) |
| -------- | -----------------: | --------------: | ------------------: | --------------------------: |
| 2-0-1.25 | 591/8460/231 (231) | 63/9151/68 (65) |           657 (657) |                   493 (493) |
| 2-0-1.5  | 538/8521/223 (223) | 54/9167/61 (58) |           617 (617) |                   388 (388) |
| 2-0-2.0  | 385/8708/189 (189) | 31/9198/53 (50) |           490 (490) |                   277 (277) |
| 2-1-1.25 |    85/9156/41 (41) |  5/9265/12 (12) |           515 (515) |                   302 (302) |
| 2-1-1.5  |    79/9167/36 (36) |    4/9270/8 (8) |           484 (484) |                   214 (214) |
| 2-1-2.0  |    55/9201/26 (26) |    2/9272/8 (8) |           339 (339) |                   138 (138) |
| 2-2-1.25 |      19/9261/2 (2) |    0/9277/5 (5) |           409 (409) |                   188 (188) |
| 2-2-1.5  |      17/9263/2 (2) |    0/9278/4 (4) |           380 (380) |                   123 (123) |
| 2-2-2.0  |      13/9269/0 (0) |    0/9278/4 (4) |           237 (237) |                     68 (68) |
| 3-0-1.25 |   196/8992/94 (94) | 15/9242/25 (24) |           579 (579) |                   382 (382) |
| 3-0-1.5  |   175/9019/88 (88) | 13/9250/19 (18) |           544 (544) |                   288 (288) |
| 3-0-2.0  |   120/9090/72 (72) |  7/9257/18 (17) |           408 (408) |                   195 (195) |
| 3-1-1.25 |       9/9272/1 (1) |    0/9279/3 (3) |           364 (364) |                   150 (150) |
| 3-1-1.5  |       8/9273/1 (1) |    0/9279/3 (3) |           333 (333) |                     91 (91) |
| 3-1-2.0  |       7/9275/0 (0) |    0/9279/3 (3) |           196 (196) |                     48 (48) |
| 3-2-1.25 |       0/9282/0 (0) |    0/9282/0 (0) |           202 (202) |                     56 (56) |
| 3-2-1.5  |       0/9282/0 (0) |    0/9282/0 (0) |           172 (172) |                     25 (25) |
| 3-2-2.0  |       0/9282/0 (0) |    0/9282/0 (0) |             79 (79) |                     12 (12) |
| 4-0-1.25 |    85/9156/41 (41) |  5/9265/12 (12) |           515 (515) |                   302 (302) |
| 4-0-1.5  |    79/9167/36 (36) |    4/9270/8 (8) |           484 (484) |                   214 (214) |
| 4-0-2.0  |    55/9201/26 (26) |    2/9272/8 (8) |           339 (339) |                   138 (138) |
| 4-1-1.25 |       1/9281/0 (0) |    0/9282/0 (0) |           240 (240) |                     74 (74) |
| 4-1-1.5  |       1/9281/0 (0) |    0/9282/0 (0) |           210 (210) |                     36 (36) |
| 4-1-2.0  |       0/9282/0 (0) |    0/9282/0 (0) |           105 (105) |                     16 (16) |
| 4-2-1.25 |       0/9282/0 (0) |    0/9282/0 (0) |             51 (51) |                       4 (4) |
| 4-2-1.5  |       0/9282/0 (0) |    0/9282/0 (0) |             39 (39) |                       1 (1) |
| 4-2-2.0  |       0/9282/0 (0) |    0/9282/0 (0) |             14 (14) |                       1 (1) |
