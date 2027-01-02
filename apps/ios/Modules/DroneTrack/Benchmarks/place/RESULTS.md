# Background place search on real pictures

**Missed the 80% target.** The checked tracker reached **194/498** covered pictures,
up from 189 (39.0% versus 38.0%). The five gains were on XYZ. There were
no lost locks, wrong locks or position overruns in this replay. Neither
the rotation nor the quick desk recording improved. The proposal by itself
was correct on 75.1%, short of the goal even before transfer and checking.
This is an experiment with no deployment or flight authorization.

The local merge c34f031ac combines d86b4aa1f with the requested ea9853aa5
turn-limit change. It followed the frozen base scores below. I chose the
4,096-feature cap across all scan views. The two budgets tied on TUM, but
in simulation the uncapped alternative lost two existing locks. One search
runs at a time and takes the newest eligible picture. The running tracker
retains priority for every lock. A worker answer can only seed a new
independent fit after tracking it into the current picture.

## Merged gate

The single merged pass used the same input and coverage masks. The refind
branch alone matched the e24edbfc2 baseline counts. All six search settings
matched each other. Including floor and desk 2, the final result was
229/376/0 on 605 covered pictures and 239/3,287/0 on all pictures. No
stated position or turn limit was exceeded. **49 of 239 locks had an
unstated turn limit**, 24 of them on the original six. The five-degree
criterion still applied to each. The largest finite turn limit was
0.2470 rad (14.15°). Infinite limits are excluded from that maximum.

The new XYZ lock at feed index 214 had position and angle errors 0.0119 m
and 0.0088 rad. Its stated limits were 0.1330 m and 0.1422 rad, including
the transfer charges. The age and motion charge is additional to normal
tracking error. A finite bound was never substituted for an unstated one.

| Requested interval | Budget | Covered starts | Right / silent / wrong | Right % | Covered gap s |  Max m | Max finite rad |
| ------------------ | ------ | -------------: | ---------------------: | ------: | ------------: | -----: | -------------: |
| Every picture      | Both   |            445 |              194/304/0 |   38.96 |         4.302 | 0.2012 |         0.2470 |
| Every second       | Both   |            229 |              194/304/0 |   38.96 |         4.302 | 0.2012 |         0.2470 |
| Every third        | Both   |            156 |              194/304/0 |   38.96 |         4.302 | 0.2012 |         0.2470 |

These intervals are requests on the original six. Invalid pictures,
busy time and priority on loss affect actual starts. The longest gap
across full recordings was 170.589 s in the hall. The maximum position
limit across all issued fixes was 0.2297 m. That is the picture's reported
position bound on receipt, including old-picture transfer. The separate
80 ms camera lag is included in the replay. No device wall-clock claim
follows. See the [method, cost and rights](README.md) for details.

### Recorded pictures

In each count column the order is **right / silent / wrong**. A question mark counts additional poses issued without reference truth. Hall has no covered pictures. The gap and limits at the right use the complete recording. XFeat was only evaluated on covered pictures.

| Recording | Covered |   Before | Simple proposal | XFeat proposal |  Checked |
| --------- | ------: | -------: | --------------: | -------------: | -------: |
| XYZ       |     232 | 179/53/0 |        214/18/0 |       209/23/0 | 184/48/0 |
| Rotation  |     114 |  3/111/0 |         94/17/3 |        89/24/1 |  3/111/0 |
| Desk      |      33 |   1/32/0 |         23/10/0 |         27/5/1 |   1/32/0 |
| Room      |      66 |   6/60/0 |         43/21/2 |        32/31/3 |   6/60/0 |
| Blank     |      53 |   0/53/0 |          0/53/0 |         0/53/0 |   0/53/0 |
| Hall      |       0 |    0/0/0 |           0/0/0 |          0/0/0 |    0/0/0 |
| Floor     |      98 |  35/63/0 |         61/37/0 |        80/18/0 |  35/63/0 |
| Desk 2    |       9 |    0/9/0 |           6/3/0 |          4/5/0 |    0/9/0 |

| Recording |  All |   Before | Simple proposal |  Checked |   Gap s |  Max m | Max finite rad | Unstated turn |
| --------- | ---: | -------: | --------------: | -------: | ------: | -----: | -------------: | ------------: |
| XYZ       |  246 | 188/58/0 |        224/22/0 | 193/53/0 |   1.599 | 0.2012 |         0.2470 |            24 |
| Rotation  |  221 |  3/218/0 |   157/57/5 + 2? |  3/218/0 |  21.704 | 0.1269 |         0.0915 |             0 |
| Desk      |  184 |  1/183/0 |        24/160/0 |  1/183/0 |  18.307 | 0.0878 |         0.0730 |             0 |
| Room      |  434 |  6/428/0 |        50/382/2 |  6/428/0 |  42.804 | 0.1700 |         0.0771 |             0 |
| Blank     |  139 |  0/139/0 |         0/139/0 |  0/139/0 |  13.908 |      — |              — |             0 |
| Hall      | 1707 | 1/1706/0 |      63/1623/21 | 1/1706/0 | 170.589 | 0.2297 |         0.0273 |             0 |
| Floor     |  402 | 35/367/0 |        63/339/0 | 35/367/0 |  40.608 | 0.2148 |         0.1042 |            25 |
| Desk 2    |  193 |  0/193/0 |         8/185/0 |  0/193/0 |  19.305 |      — |              — |             0 |

The standalone gradient pass got 374/498 right (75.1%). It issued five
wrong poses on covered pictures and 28 wrong poses across the full six.
The offline XFeat pass got 357/498 right and five wrong on covered pictures.
Across all eight covered sets both methods had the same totals, 441 right
and five wrong. XFeat was dropped. Neither result supports direct publication.
The 53 covered blank pictures were silent for both. The hall had no
witnessed coverage, one tracker lock, and a large gap in reference poses.

### Protocol and revisions

- Tracker e24edbfc2 with the distance overlay b0046a143, historical
  harness 74e7bade8. Time-prefix depth scan, compressed 480×270 feed and
  full helper packets. Paired baseline lock masks matched frame for frame.
  Eight views fit both index budgets. No new recordings were downloaded.
- The attack test fdbd28ceb preceded integration 25befefa5. Replaying the
  attacks on the stock tracker gave three wrong locks with doubled depth
  and five on an inset display. The added input vetoes 519c3cbb3 check
  inconsistent parallax and a uniform surrounding border. The first mirror
  fixture had reversed pixels but an unreflected path, which was correctly
  rejected at scan input. For the independent mirror test 010fd5d16 also
  reflected the camera path. The existing lock and start thresholds stand.
- Development used only XYZ, rotation and desk. The first bare-tracker
  replay stopped after a baseline mismatch on XYZ (192 covered locks,
  historical 179). The historical stereo window can augment tracks.
  Restoring the distance overlay fixed the comparison. No check set was
  used to make that change.
- V1 (010fd5d16) pooled the old-image landmarks and scored 183/196/0
  after checks on the 379 covered development pictures. Almost all its
  transfers failed the old-image resection. V2 (9dfcb35fb) used one
  coherent view to carry motion and scored 188/191/0 at every cadence.
  Read-only traces on these two versions were confined to development.
- V3 (c655840b3) added a coarse flow prediction and allowed another
  attempt during weak flow. At cadences one and two it scored 189/190/0
  but lost two existing locks. At cadence three it scored 188/191/0 with
  no losses. Rejected. V2F (d05acb8de) retained V2 with foreground
  verification limited to eight views on larger scans. Its development
  summary matched V2 exactly. V2F alone proceeded to the single base check
  pass on room, floor, desk 2, hall and blank. XFeat ran once per covered
  set with the same standalone solver.
- V2F passed 11 deterministic tests and the real-worker attack test,
  including equal support, mirrored and repeated scenes, wrong scale,
  partial moving foreground, a half-frame occluder, reflections, an inset
  screen, sparse scan and an unobstructed control. The C++ worker test
  exercised cadence, stale results, reset, motion and error charges.
  A borderless replay, jointly scaled poses and depth, and arbitrary
  reflected or changed scenes remain unproven.
- Simulated ground starts used f37566915 measured phone walks at the
  eight homes, 18 factory sites and 18 ranch sites. Both versions loaded
  1,475 keys over 44 sites. Neither passed the start check at any site
  or locked on any of 4,444 grounded pictures. The paired stream includes
  virtual optics and telemetry. It omits the radio, codec and flight guard.
  The search does not authorize ground starts or make a free-space claim.

## Simulated flights

The runs use the eight existing long routes, numbered 0–7 on disk and
shown as homes 1–8. The seventh includes three batteries. The scorer
pairs every flight number, timestamp, reference position and delay.
Counts compare the body position and camera rotation at exposure. Gaps
end at the next lock or the end of that flight. The table gives right /
silent / wrong followed by the longest gap. Lost and gained refer to
individual usable lock decisions on the same pictures. Turn overruns
only apply when stated.

| Home | Pictures |                Before |                  Full |                Capped |
| ---- | -------: | --------------------: | --------------------: | --------------------: |
| 1    |     2849 |   29/2820/0 · 281.7 s |   29/2820/0 · 281.7 s |   29/2820/0 · 281.7 s |
| 2    |     3022 |  101/2921/0 · 288.1 s |  101/2921/0 · 288.1 s |  101/2921/0 · 288.1 s |
| 3    |     2942 |   81/2861/0 · 281.9 s |   81/2861/0 · 281.9 s |   81/2861/0 · 281.9 s |
| 4    |     2471 |  212/2259/0 · 187.1 s |  212/2259/0 · 187.1 s |  212/2259/0 · 187.1 s |
| 5    |     2877 |   10/2867/0 · 286.3 s |   10/2867/0 · 286.3 s |   10/2867/0 · 286.3 s |
| 6    |     2533 |   28/2505/0 · 250.1 s |   28/2505/0 · 250.1 s |   28/2505/0 · 250.1 s |
| 7    |    11535 | 298/11237/0 · 373.2 s | 351/11184/0 · 372.8 s | 298/11237/0 · 373.2 s |
| 8    |     2865 |   68/2797/0 · 275.3 s |   68/2797/0 · 275.3 s |   68/2797/0 · 275.3 s |

| Version | Locks |       R/S/W | Lost | Gained | Worst gap s | Position overruns | Turn overruns | Largest position limit m |
| ------- | ----: | ----------: | ---: | -----: | ----------: | ----------------: | ------------: | -----------------------: |
| Before  |   827 | 827/30267/0 |    0 |      0 |       373.2 |                 0 |             0 |                   0.2532 |
| Full    |   880 | 880/30214/0 |    2 |     55 |       372.8 |                 0 |             0 |                   0.2634 |
| Capped  |   827 | 827/30267/0 |    0 |      0 |       373.2 |                 0 |             0 |                   0.2532 |

The merged run reproduced the base lock masks for both candidate budgets.
The capped tracker retained all baseline locks, with zero gains. The full
search gained 55 but lost two on home 7. This is why the cap is the
default despite the full search's higher total. Of the 827 capped and 880
full locks, respectively 153 and 177 had no finite turn limit. The largest
finite turn limit was 0.1610 rad for both candidates. Both the before and
after pad runs matched the base result exactly.

The base simulation ran the search on the deterministic replay clock.
The tracker process CPU includes the search at collection. Across all
31,094 pictures its mean / p95 ms was 7.38 / 18.65 before, 15.41 / 36.50
full and 18.24 / 33.96 capped. The capped worker finished more often and
therefore used more mean CPU. At the **3× iPhone ESTIMATE** plus 20 ms
for map and decoding, that capped workload gives 74.7 ms mean and 121.9 ms
p95 of combined work. This supports a background step with skipped starts.
It does not demonstrate 10 Hz foreground latency, a particular duty cycle,
thermal behavior or operation beside the real decoder and map.

The original long-flight test was already red. It recorded 17 issues,
five missed reacquisitions, nine missing final positions and three error
percentile failures. The percentile checks include weak poses. The full
search had 15 issues and the capped run had the same categories and
counts as the original. No tolerance was changed. The base capped run
hit the queue limit on its last route. The entire last route was rerun
and the partial trace was excluded.

After merging, 12 selected tests including the turn-limit test passed,
as did the separate real-worker attack test and the three scoring tests.
The merged long-flight run had the same assertion failures as the base.
The queue interrupted the merged capped simulation during home 7.
Homes 7 and 8 were run to completion separately. Neither interrupted
segment contributed to the counts. There was only one merged recording
pass and no retuning on the check set.

## Scope and unresolved issues

The ground check still fails everywhere tested. The independent checks
still reject most candidate recoveries during turns. A motion chain can
also break before the worker answers. The results establish neither
physical phone performance nor safe localization in new places, bright
reflections, full-frame display replays, or simultaneous map and camera
scale errors. They give no guarantee on pictures where the tracker is
silent. The two owner-held recordings and both namings of homes 33–40
remain untouched.

For reproduction, see [the benchmark notes](README.md). The standalone
optical limits are proxies. Pose-only proposals have no public safety
contract. All checked errors are measured against the tracker's own
issued limits. There is no learned model in the C++ implementation.
