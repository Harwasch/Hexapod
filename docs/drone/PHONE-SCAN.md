# Opening phone scan · Swift simulation

**Owner decision, 2027-01-01 17:08 UTC.** The person confirms the column. The phone can object. Measurement-based launch clearance is retired. Both measured modes launched **0/44** with the new flow. The narrowest home sweep needed 67.658 cm (about 68 cm) on each side. Only 83 of 1,051,104 cells had even one complete view at zero added pose error. Both phone types captured distances in all 54 earlier scenes.
Neither proved a complete shaft. Fixing the map also removed six simulated launches.
The tracker and the map have separate vetoes.

## The person confirms · simulation only

The [inspection](../../apps/ios/Modules/DroneKit/Sources/DroneKit/LaunchInspection.swift) is a separate one-start record. It can never turn a ray, a missed detection, a confirmation or a mark into a free cell. No app switch is enabled.

**Objections first.** Use 75 pictures in 14.8 s at 5 Hz, 256×192, focal length 128 px, horizontal blur and ±3 luma counts of noise. Require 75% sharp and lit, at least 12 pictures. Sample every seventh interior pixel. At least 4,150 samples must measure 32–246 and at least 25 of those have a two-pixel gradient ≥16. These are proposed gates. An unusable picture cannot complete a view. At least three consecutive usable frames support local parallax or a moving edge. Compare two early down-looking pictures on the pad plane. Depth contributes an additional veto only.

[Blind trial](../../tools/drone/phone-scan/ObjectionTests.swift) uses the old 40 positions for comparison, plus 40 per object with new positions and backgrounds. The thresholds were frozen before the new scores. Eight box proxies, half the glass completely invisible. Stop the pass before the 8.5 cm phone envelope hits an object. Count an object only if an alarm ray intersects it, excluding invisible glass. An unrelated veto still blocks. Separately clear only the test column in 216 synthetic controls across homes, factory and ranch, three lighting gains and three wall treatments where walls exist.


**Without LiDAR, treat the person as the only check.** Human reliability remains unmeasured. The picture cues missed 190/320 held-out objects and objected in 56/72 empty factories. A failed inspection blocks the button independently of an alarm. Do not count it as an object found.

| Per 40 | Original pictures | Original + depth | Held parallax | Held edges | Held change | Held pictures found / missed | Held + depth found / missed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 mm wall-coloured cord | 12 | 37 | 5 | 8 | 1 | 11 / 29 | 39 / 1 |
| Lamp | 21 | 32 | 10 | 7 | 0 | 12 / 28 | 36 / 4 |
| Shelf edge | 11 | 36 | 21 | 11 | 0 | 24 / 16 | 39 / 1 |
| Open door | 28 | 28 | 23 | 23 | 0 | 26 / 14 | 35 / 5 |
| Hand proxy | 13 | 37 | 14 | 2 | 0 | 15 / 25 | 38 / 2 |
| Glass shelf | 0 | 18 | 0 | 0 | 0 | 0 / 40 | 18 / 22 |
| Pole | 29 | 35 | 12 | 16 | 0 | 22 / 18 | 39 / 1 |
| Branch | 6 | 36 | 17 | 11 | 0 | 20 / 20 | 39 / 1 |
| Found / 320 | 120 | 259 | 102 | 78 | 1 | 130 | 283 |
| Empty vetoes / 216 | 60 | 61 | 17 | 57 | 0 | 60 | 61 |

Parallax plus change found 103 with 17 empty vetoes, edges plus change 79 with 57, parallax plus edges 130 with 60. Depth alone found 283 with two. No post-hoc veto removed. Empty controls supplied 16,035/16,200 usable pictures. On positive held-out passes a further 35 picture vetoes and four combined vetoes missed the object they were meant to detect.

In the separate wrong-confirmation model, 53 held-out objects intersected the calm vertical climb. Of those, 38 produced no picture veto and 23 no combined veto. Even after excluding phone encounters, six and three remained. Across silent collisions, the aircraft centre rose 21–115 cm before impact at 0.34–0.60 m/s, 0.009–0.029 J translational only. [Guard replay](../../apps/ios/Modules/DroneKit/Tests/DroneKitTests/LaunchInspectionTests.swift) held reported height at 40 cm, with or without 30 cm/s lateral drift for 1.3 s. Sticks stayed neutral. Drift initially returned blocked. Both requested landing at the eight-second takeoff timeout. Neither demonstrated an immediate stop or successful landing.


**Motion.** Film the pad from above, lower to one side, look across while moving to the other side. Raise the phone, sweep back, tip up and withdraw. Keep the screen facing you. One hand moves 80 cm across at 31–98 cm above the starting centre. The shorter reach simulations use 68 or 56 cm travel and peak at 88 or 78 cm. A request up to 48 cm half-width and 180 cm top shortens this to 12 s. These are simulated reaches only. The child case measures geometry, with no assumption that a child can safely perform this task.

Use the narrowest complete observed sweep per seed rounded **out** in cm. Actual requests always have to fit. The horizontal half-width / top pairs below include the upper cap at the 132 cm climb limit. No request means no confirmation.

- Homes 1–8 use 73/196, 71/195, 70/195, 72/197, 71/195, 71/195, 79/206, 70/194.
- Factory 1 and 7 use 91/210 and 81/204. All others unknown.
- Ranch 1–18 use 74/198, 73/199, 73/196, 73/195, unknown, 74/195, 74/200, 75/196, 76/196, 76/198, 73/196, 75/193, 75/197, 75/196, 76/200, 74/196, 75/195, 74/195.

The inspection grid partitions those dimensions into bins no larger than 16 cm. Passed means a bounded phone centre inside a bin at an exposure. No credit for an assumed hand. Viewed means a lit, in-frame centre within 1.75 m including uncertainty and a distinct background patch consistent in three images or at least eight depth samples behind the reticle with no nearer return. These are fallible visibility checks. Patch matches can land on the wrong surface. Pose errors include 2% scale, 0.7 mm/s horizontal drift and bounded vertical drift. A simulated 8.5 cm envelope stops sampling before phone contact. It can overestimate contact. The ideal frustum count ignores occlusion and lighting and never enables the button. Require the phone to withdraw beyond the edge and its uncertainty. Verify independently that the person stepped clear. The simulator has no body tracker.


At 81 cm half-width and 204 cm top in a separate textured fixture, 1,573 bins. Entries give phone passes, then view-only and still missing for pictures and depth. All of these withheld confirmation.

| Path | Phone | Pictures viewed / missing | Depth viewed / missing |
| --- | ---: | ---: | ---: |
| Standard | 16 | 1,411 / 146 | 1,554 / 3 |
| Short | 14 | 1,375 / 184 | 1,552 / 7 |
| Child reach | 21 | 1,333 / 219 | 1,533 / 19 |
| Tilt +14° | 16 | 1,351 / 206 | 1,543 / 14 |
| Twice as fast | 15 | 1,108 / 450 | 1,518 / 40 |
| Cut corners | 16 | 1,397 / 160 | 1,543 / 15 |
| Halfway | 14 | 666 / 893 | 896 / 663 |
| Face away | 16 | 536 / 1,021 | 804 / 753 |
| Dark | 16 | 0 / 1,557 | 0 / 1,557 |
| Beside pad | 0 | 0 / 1,573 | 0 / 1,573 |

Standard ideal framing reached all 1,573. At 91 cm half-width it missed seven of 2,016. The 40 cm half-width example at 12 s left 26/275 missing with pictures and none with depth. No smaller measured guard request is assumed. [Tests](../../tools/drone/phone-scan/ReviewTests.swift) also reject the previous start, a 10 cm move, a second press or second phone and every invalidation.


**Start attempts.** Disposable build, 60 s limit. All runs ended grounded at 10.30 s. No flight coverage, contact or post-start data. At 5 Hz, the 27 sized scenes produced these totals over their inspection bins.

| Site | Phone passed | Pictures viewed / missing | Depth viewed / missing | Confirmable pictures / depth | Starts pictures / depth |
| --- | ---: | ---: | ---: | ---: | ---: |
| Homes | 121 | 7,570 / 1,227 | 8,637 / 160 | 0 / 4 | 0/8, 0/8 |
| Factory | 28 | 1,996 / 1,565 | 2,947 / 614 | 0 / 0 | 0/18, 0/18 |
| Ranch | 204 | 12,038 / 9,858 | 16,326 / 5,570 | 0 / 0 | 0/18, 0/18 |

Sampling the same motion at 15 Hz for visibility while keeping objection pictures at 5 Hz improved completion. In the 81 cm fixture the 1,573 cells split into 21 passed, 1,505 viewed and 47 missing with pictures, or 21 / 1,551 / 1 with depth. Short reach missed 56 / 1 and child reach 60 / 10. Even the 40 cm example left six missing with pictures. No complete picture-only movement established.

| Site at 15 Hz | Phone passed | Pictures viewed / missing | Depth viewed / missing | Confirmable pictures / depth | Starts pictures / depth |
| --- | ---: | ---: | ---: | ---: | ---: |
| Homes | 136 | 8,301 / 481 | 8,679 / 103 | 0 / 6 | 0/8, 0/8 |
| Factory | 34 | 2,536 / 1,019 | 3,285 / 270 | 0 / 0 | 0/18, 0/18 |
| Ranch | 229 | 15,494 / 6,377 | 17,300 / 4,571 | 0 / 0 | 0/18, 0/18 |

Depth enabled home 1, 2, 3, 5, 6 and 8 confirmations. Home 4 lacked one cell and 7 lacked 102. Pictures lacked 29–165 in every home. The owner wording “Works on every iPhone” is unsupported.

One factory and one ranch veto per mode. Neither measured tracker input achieved lock on any seed. With legacy tracker input, depth confirmations on homes 1, 3, 6 and 8 produced four blocked attempts at 1.25 s. Actual half-widths at that tick for 1, 3 and 8 were 88.4, 78.2 and 76.3 cm against 73, 70 and 70 inspected. Home 6 issued no vertical sweep. The guard must check the actual sweep again. The earlier unconditional experiment below used different dimensions and repeated attempts.

**Handoff to the guard.** Use one serial `LaunchReviewConsumer` per aircraft. Match the guard-issued start ID, mission revision, tracking epoch, phone, aircraft and column against current observations. Check expiry and revocation on every use. Consume atomically on the real attempt, never in preview. Retire even on refusal. The test double accepts only vertical ascent contained by `LaunchColumn.containsClimb`. End at the first exit, completion or landing. Outside, require ordinary evidence. Never reuse on battery change. Keep all guard and pad checks. The [disposable simulator](../../tools/drone/phone-scan/owner.py) supplies a copied snapshot solely on that attempt. No production guard implementation here.

Pad motion, tracking interruption, device change, touch, mission change, a person or an objection revoke the response. A new pass is mandatory. Reject nonmonotone samples, gaps over 300 ms, excessive speed, unknown error or error above 4 cm. Allow three seconds from last inspection to attempt for stepping back and tapping, at most 18 s from the first picture. The intrusion time remains unmeasured. Wiring real event sources and synchronising two real phones remain open.

**[Screen](../../apps/ios/Modules/DroneKit/Sources/DroneKit/LaunchInspectionView.swift).** Dashed column, cyan path, orange missing parts without words, red objection. One line at a time. “Step back”, “Air above clear?”, “Confirmed”, “Clear this and repeat” or “Scan again”. Suggested site copy is “Check above the drone. Thin cords can be missed.”

### Apple witnesses to test later

[ARKit](https://developer.apple.com/documentation/arkit/verifying-device-support-and-user-permission) starts at A9, including iPhone 6s. This package targets [iOS 26](https://support.apple.com/guide/iphone/iphone-models-compatible-with-ios-26-iphe3fa5df43/26), iPhone 11 or SE 2 and later. Query support at runtime. [Raw features](https://developer.apple.com/documentation/arkit/arframe/rawfeaturepoints) fluctuate. [Scene depth](https://developer.apple.com/documentation/arkit/arconfiguration/framesemantics-swift.struct/scenedepth) needs LiDAR. [People occlusion](https://developer.apple.com/documentation/arkit/occluding-virtual-content-with-people) starts at A12 (XS/XR). Apple gives no guaranteed rate or isolated-hand recall.

[Apple’s Core ML catalogue](https://developer.apple.com/machine-learning/models/) lists third-party image models. DETR ResNet50 F16 segmentation takes 51 ms on iPhone 14 and 43 ms on 15 Plus, both without LiDAR. Depth Anything V2 Small F16 takes 33.90 ms on 15 Pro Max and 26.21 ms on 16 Pro. No minimum handset or non-Pro depth timing established by these examples. [Apple Depth Pro](https://machinelearning.apple.com/research/depth-pro) reports 0.3 s on a GPU, no comparable phone result. None contributed to these counts.

For a later offline test, use an inert model in controlled fixtures. Try SE 2, 11, 14, 15 Plus and a LiDAR control. Check model load, then replay the same positive and empty passes blind. Record p50/p95 end-to-end delay, dropped frames and thermal slowdown over ten repeats. Score each witness and union by object and empty room, including unresolved views. No customer pictures or flight.

## How much air the guard needs

[Instrumented guard](../../tools/drone/phone-scan/column.py), default harness and legacy tracker input to get as far as a request. Homes 1–8, factory and ranch 1–18. Deduplicate repeated evaluations at the same tick. Keep the full 132 cm launch, separate from short velocity stops. Only 8/8, 2/18 and 17/18 seeds reached this call. All heights below are above the placed aircraft centre, 3.2 cm above the surface.

The level half-body is 9.05 × 3.2 × 8.85 cm. With yaw and tilt the trace gives 13.06 horizontally and 5.72–5.99 vertically. Add 8 cm on every face, the time-dependent position and stopping uncertainty U and drift D. The vertical telemetry discrepancy was zero. Side H is the measured half-width in both axes. Top T includes origin offset and upper cap. The final prism rounds out around **all** requests, including horizontal displacement. Extremes in different columns need not coincide.

| Site / mode | Calls | U / D, cm | H / T, cm | Prism H / T | Cells with even one witness / air cells | Tolerable additional error, cm | Obtained pose | Pixel / scale / range bias / focal / model, cm |
| --- | ---: | --- | --- | --- | ---: | --- | --- | --- |
| Homes depth | 1,251 | 46.6–91.5 / 0–0.58 | 67.7–112.6 / 193–239 | 114 / 239 | 0 / 30,720 | none | unknown | .053 / 5.77 / 4.49 / 4.49 / 6 |
| Factory depth | 62 | 56.4–225.3 / 0–9.57 | 77.8–246.3 / 204–372 | 249 / 373 | 61 / 437,184 | 0–3.0 for those 61 | unknown | .053 / 10.26 / 6.84 / 6.84 / 6 |
| Ranch depth | 2,919 | 49.5–252.0 / 0–4.08 | 70.6–273.1 / 193–397 | 277 / 397 | 22 / 583,200 | 0–1.6 for those 22 | unknown | .053 / 11.15 / 7.31 / 7.31 / 6 |
| Pictures, same three sites | same geometry | same | same | same | 0 / 1,051,104 | ineligible | unknown | .053 / unverified / — / same / ≥22 |

Geometry and counts are measured in simulation. Last column gives separate scales for comparison. Pixel is an assumed ½ px per axis at 150 cm and f=1414. Model is the two-sigma range deduction at that distance. Shared worst cases assume 2% scale from pad, 1% depth bias and 1% focal. With H and T in metres, use 2√(2H²+T²) cm and (√((1.25+√2H)²+T²)+.718)/.99 cm for each sensor term on a level walk. These triangle bounds ignore partial cancellation against the tap. Focal acts transversely, range along the ray. Their worst projections and the longest lever need not coincide. Pixel and model already enter the fit. Do not add the row as a pose estimate.

[Cell audit](../../tools/drone/phone-scan/Native.swift) saves x y z, maximum allowed error in mm and view per cell in `cells-mm.txt` (−1 means none even at zero). This optimistic test ignores endpoint vetoes and the existing 27.8 cm map restriction. Even the **least** shortfall over individual requests was 1,200 / 1,452 / 1,200 cells. Placement supported only 384/2,048, 756/19,008 and 863/23,328 columns. At physical poses the counts with a witness were 0 / 68 / 23. With perfect dense depth to 5 m they rose to 9,749 / 27,879 / 45,288. A single missing pixel vetoes the entire projected cube. The assumed 5% dropout and limited angles dominate. No finite pose improvement fixes those holes.

### Native fit

The native [joint solve](../../apps/ios/App/Drone/SpinFit.swift) eliminates landmarks, fixes placement and keeps translation/yaw cross terms. Assume known gravity, 1 cm/axis and 0.2° AR increments per ½ s, 2% depth sigma. Reserve whole tracks and every fifth exposure including its AR observation. Require 24 independent matches in five regions per validation link, connection to placement and a reserved exposure. Reject conflicts. Use the larger of the worst held-out link mean and 3.7√trace(JCJᵀ), plus linearisation and full shared errors. This is a conditional 99% four-parameter Gaussian model per view. No hardware calibration is supplied.

On the textured 2 m control, measured covariance term 2.15–2.50 cm, held-out 0.10–0.32, linearisation <0.001, worst scale 5.43 and worst focal and depth 5.98–6.03 each gave **19.58–19.97 cm** over the local test box (±1 m, −1 to +2.32). It cannot certify larger guard boxes. Twenty textures gave 100 accepted views each for clean, 1% and 2% AR scale, drift, 1% focal, 1% range and combined faults. Zero outside / 700, maximum 0.210 times stated. These are the original camera-origin attacks. The pad-origin rerun was cancelled and has no result. Native luma registration in seed 1 at each site gave zero bounds in 105 views. A wrong picture at closure, 32 cm slipped closure or slipped reserved picture each yielded zero bounds. Repeated views share a target. This test cannot establish field calibration.

### Is 11 cm physical?

No. With disparity d=fB/Z, one pixel costs approximately Z²/(fB). At 75 cm and 30 cm span this is 1.33 mm. Eleven 1920×1440 frames of an integer-shifted textured plane with ±3 luma noise, known poses and no depth gave the following production matcher results. Each entry is number of raw estimates / largest absolute error in cm.

| Plane | 30 cm | 60 cm | 125 cm |
| --- | ---: | ---: | ---: |
| 75 cm | 2,297 / 0.27 | 3,500 / 0.25 | 41 / 0.06 |
| 2 m | 7,396 / 1.54 | 6,785 / 1.70 | 4,539 / 0.95 |
| 3 m | 8,375 / 5.97 | 8,828 / 6.45 | 4,746 / 1.10 |
| Plain, each range | 0 | 0 | 0 |

Independent full-row matching across the span lost all near tracks at 125 cm. The sliding matcher still sees shorter pairs. The 4.5% + √2 × 2% sigma floor is an assumption protecting against shared errors. A plane cannot test wrong surfaces or recover metric scale. Keep it and the picture-only veto.


## Earlier unconditional owner clearance experiment · simulation only

[Staging](../../tools/drone/phone-scan/owner.py) modifies disposable copies only with explicit `--confirm`. Remove all phone free votes. If no objection, a vertical lift may use the claim only inside the traced prism and only to 132 cm of centre travel. Upper cap covers the hull at that height. The pad still needs support. No mark, obstacle, boundary or lost evidence page is waived. No free cell is written.

One [15 s path](../../tools/drone/phone-scan/Hand.swift) starting at the pad winds five times at 20 cm radius, rising 132 cm, phone face horizontal. Assume a centred 150 × 70 × 8 mm phone, no hand credit. Subtract the initial offset. Bound the remaining simulated drift, corner yaw and 2% scale by 3.90 cm at worst. At 100 Hz count a touch only if the reported centre stays inside the cell expanded by the half-body and shrunk by this error. Even a guaranteed intersection leaves the rest of the voxel unknown. Coordinates of all other cells are in `untouched.txt`. Above the path and beyond its narrow central band remain uncovered.

| Site | Actual touches | Guaranteed touches / air cells | Uncovered | Depth / pictures / legacy tracker launches |
| --- | ---: | ---: | ---: | --- |
| Homes 1–8 | 800 | 556 / 30,720 | 30,164 | 0 / 0 / 0 |
| Factory 1–18 | 1,944 | 1,177 / 437,184 | 436,007 | 0 / 0 / 0 |
| Ranch 1–18 | 1,800 | 1,266 / 583,200 | 581,934 | 0 / 0 / 0 |

Even the smallest individual examples left 1,133/1,200, 1,393/1,452 and 1,131/1,200 untouched. The 60 s trials used the existing 480×270 / 96×54 simulated walk and upward pictures. The pass vetoed two homes with depth and none with pictures. Neither measured mode reached a launch sweep. Pictures failed to seed landmarks in all factory and ranch runs. Legacy tracking with the same depth pass ended 21 grounded, 12 blocked and 11 `noDraughtStop`. An exposed path has infinite stop reserve under the profile's positive residual wind. All stopped at 10.30 s with zero coverage and no contact. There was no onward flight to score.

[Objection trial](../../tools/drone/phone-scan/Pass.swift), 40 synthetic placements per box proxy in the central column. Sample at 2 Hz until phone contact. Require a ray intersecting that object and a return or warning within 4 cm. Any objection also counts unrelated vetoes in the 70 cm half-width, 190 cm high test window.

| Object | Depth found / missed | Pictures found / missed | Any picture veto | Phone hits | Aircraft hits if ignored |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lamp | 40 / 0 | 0 / 40 | 21 | 32 | 10 |
| Shelf edge 18 mm | 39 / 1 | 0 / 40 | 25 | 12 | 13 |
| Open door | 40 / 0 | 4 / 36 | 26 | 27 | 13 |
| Branch | 39 / 1 | 2 / 38 | 30 | 12 | 11 |
| Cord 8 mm | 39 / 1 | 2 / 38 | 32 | 6 | 9 |
| Pole 35 mm | 40 / 0 | 0 / 40 | 24 | 16 | 5 |
| Glass shelf | 20 / 20 | 0 / 40 | 24 | 25 | 19 |

Half the glass transmitted everything. The other half retained 5% contrast and 35% depth returns. These are assumptions. The phone itself hit 130/280 objects. With all objections ignored, a separate calm, level 10 ms ascent model made 80 contacts 17.9–114.9 cm above the starting centre at 0.336–0.600 m/s. Translational energy 0.009–0.029 J uses [DJI's 160 g transceiver configuration](https://www.dji.com/uk/neo-2/specs?set_region=GB), excluding rotor energy. At most 19/80 entered even the forward frustum 120 ms early. No inference of detection or braking. Ten contacts survived every depth objection, all invisible glass. Of these, one also missed the phone body. Pictures left 23 contacts without a veto, seven also missing the body. **This experiment does not establish a safe confirmation.**

## Fixed touches

[Replay](../../tools/drone/phone-scan/Touches.swift) freezes the historical free-origin filter at `165ab6ec4` before changing scans. Use the 16 existing recordings (fl 33–40 and fl2 1–8), no new reserved flights. Replay recorded aircraft depth and warnings unchanged. Opening warnings and mesh can only obstruct. Test a 1 mm upward sweep at every colliding 4 cm lattice origin. Add wall-coloured 35 mm legs, 8 mm cords and glass panels on the quarter-path samples and 18 cm beside them. Recorded aircraft observations remain blind to insertions.

| Opening | Historical / added per margin | +8 cm | +16 cm | +20 cm | +24 cm |
| --- | ---: | ---: | ---: | ---: | ---: |
| Depth | 344,316 / 244,764 | 0 | 0 | 0 | 0 |
| Pictures | 344,316 / 244,764 | 0 | 0 | 0 | 0 |
| None | 344,316 / 244,764 | 0 | 0 | 0 | 0 |

No allowed touch to list. No tested centre was free in the new map. These refusals give no evidence of object recognition. Any acceptance prints recording, mode, margin, object and origin.

## Why the old starts worked

At `10bcb90d0` both loops supplied 12 mm + 1 mm/s pose bounds and 60 mm for ranch
walking pairs. The phone supplied nil. At `c291e4d46`, deleting those 2,988 stamps
took **54/54 clear shafts to zero**. Each home and ranch lost 144 free cells,
each factory 180. Direct matching to placement recovered 8/1/0 views and no shafts.

[Historical sensitivity](../../tools/drone/phone-scan/Sensitivity.swift), seeds 1–18
at each site, home layout seed modulo eight. Clear shafts / all free cells.
Original and recorder (2% depth sigma) keep reported poses. Shifted replaces drift
with a translation of exactly the stated length per exposure, including its mesh.
Last columns count true object interiors at cell centres and positive cube overlaps.

|  cm |       Original |     Recorder |        Shifted | Shifted inside | Shifted overlap |
| --: | -------------: | -----------: | -------------: | -------------: | --------------: |
|   0 | 54 / 2,999,456 | 54 / 851,911 | 54 / 2,996,936 |            275 |           2,236 |
|   1 | 54 / 2,985,191 | 54 / 845,371 | 54 / 2,983,661 |            257 |           2,052 |
|   2 | 54 / 2,969,192 | 54 / 839,232 | 51 / 2,970,029 |            245 |           1,927 |
|   3 | 54 / 2,958,188 | 54 / 834,142 | 45 / 2,959,116 |            213 |           1,857 |
|   4 | 54 / 2,946,921 | 54 / 830,171 | 36 / 2,946,707 |            205 |           1,905 |
|   5 | 54 / 2,934,025 | 37 / 826,242 | 33 / 2,933,770 |            187 |           1,954 |
|   6 | 54 / 2,921,624 |  0 / 819,498 | 30 / 2,922,063 |            196 |           2,019 |
|   8 | 54 / 2,893,019 |  0 / 806,417 | 10 / 2,889,927 |            186 |           2,112 |
|  10 | 18 / 2,859,186 |  0 / 790,695 |  7 / 2,854,358 |            176 |           2,169 |

At 2 cm all 8,424 shaft cells remain. Factory 8 and ranch 3 and 8 fail. At 4 cm
the recorder still passes 54/54. All 18 shifted losses were **pad vetoes**. Floor
samples exceeded the fitted level by over 4 cm. No support column went missing.
[Trace](../../tools/drone/phone-scan/Diagnosis.swift) and geometry check found
no other object within a voxel plus possible displacement of the pad.

| At 4 cm | Pad peak veto          | Missing air | Solid in air |
| ------- | ---------------------- | ----------: | -----------: |
| Homes   | 3, 4, 8, 13, 17, 18    |           0 |            0 |
| Factory | 3, 4, 8, 9, 13, 17, 18 |           0 |            0 |
| Ranch   | 3, 4, 8, 13, 18        |           0 |            0 |

## Why perfect poses opened objects

Sampling every 10.4 cm credited the whole 16 cm cube. One granting ray per false
centre from the exposure that opened it. A skirt misses the true object. A hit
intersects it somewhere along the segment.

| Site    | Depth skirt | Range skirt | Depth hit | True objects                                     |
| ------- | ----------: | ----------: | --------: | ------------------------------------------------ |
| Homes   |          58 |           0 |         1 | Textile 43, oak 9, turf 5, light 1, plaster 1    |
| Factory |          14 |         185 |         9 | Machine 103 enamel base 15 and 104 stone top 193 |
| Ranch   |           0 |           0 |         8 | Enamel roof 15, frame 17 pixel 4242 throughout   |

Frame 40 supplied 137 range skirts at the machine top. Frame 38 supplied
39 depth skirts at textiles. The trace records seed, object, exposure, pixel
and cell for each witness.

[Survey.observe](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Volume.swift)
now runs [CellProof](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/CellProof.swift)
in flight and at launch, for depth and paired ranges. Expand the cell by local
pose error. Require every projected pixel measured and its two-sigma lower depth
past the far face. Keep endpoint blocking and separate witnesses. Without any
shaft restriction **0/275** old centres pass on any exposure. This assumes resolved
surfaces. The coarse atlas takes phone obstacles only.

## What shaft-only costs

Phone free votes and the lifting exception stop at cells intersecting ±27.8 cm
horizontally, ±14 cm vertically plus calibrated rise. The guard expands its box
for pose error and drift. A wider request gets no waiver.

[Paired 60 s runs](../../tools/drone/phone-scan/cost.py), factory report stack
(guard `ee8df9467`, tracker `165ab6ec4`, explorer `f66b93ba7`, simulator `f302b3e0a`,
harness `96faa0081`, own walls, realistic readings, legacy scan). Only the shaft
restriction from `60e20f770` changes. Controls below were airborne at cutoff
without contact. Peak is horizontal distance from pad. Afterward **all six stayed
down**, 182 blocked ticks each, 10.30 s grounded cutoff, zero movement and coverage.

| Home | Before lift (s) | Peak (m) | Coarse / close (%) | Two-angle surface (%) |
| ---- | --------------: | -------: | -----------------: | --------------------: |
| 1    |            1.25 |    0.797 |      0.370 / 0.370 |                 2.749 |
| 2    |            1.25 |    0.187 |              0 / 0 |                     0 |
| 3    |            2.00 |    0.285 |              0 / 0 |                     0 |
| 4    |            1.25 |    0.369 |      0.619 / 0.619 |                     0 |
| 9    |            1.45 |    0.558 |              0 / 0 |                     0 |
| 10   |            1.25 |    0.381 |              0 / 0 |                     0 |

On default walls the `c291e4d46` control already lost all six to `noDraughtStop`.
With explorer `60e20f770` all six ended `blocked`. No post-launch comparison is possible.

## Measured walk

[Both loops](../../tools/drone/e2e/Sources/Sortie/MeasuredSpin.swift) use 480×270 luma,
1:6:1 horizontal blur, ±3 counts of noise, reported translation drift (3 mm +
0.7 mm/s horizontally) and yaw drift. Only `measured` gets 96×54 depth (1.2% noise,
5% dropout, 5 m limit). Drop fixture bounds, mesh and synthetic ranges. Use a
1.25 m inward half-circle, one tilt up and a 40 cm placement pass. Stop at blocked
segments. The simulator supplies pad and boundary. It renders no aircraft outline.

[Swift results](../../tools/drone/phone-scan/Walk.swift), 18 per row. Return counts
exclude the tap. All 1,714 views per mode lacked a verified shaft bound. Both modes
had zero ready trackers, clear shafts, free cells and overlaps. A zero error count
here has no positive safety evidence. Only depth home 4 fit six planes. Short
walks are incomplete attempts. Last columns show tracker readiness using fixture
bounds and clear shafts / free cells using the old spin with the new proof.

| Site    | Mean seconds (range) | Pictures | With depth | Old → walk ready |    Legacy | Perfect poses |
| ------- | -------------------- | -------: | ---------: | ---------------: | --------: | ------------: |
| Homes   | 12.61 (6–17.5)       |   34,283 |  2,111,356 |          18 → 12 |    0 / 76 |       0 / 416 |
| Factory | 17.5                 |   14,328 |  2,355,322 |            6 → 0 |   0 / 107 |       0 / 502 |
| Ranch   | 17.5                 |    1,621 |  2,438,753 |          18 → 18 | 0 / 2,354 |    18 / 2,592 |

Legacy and perfect had zero inside centres and overlapping cubes. The legacy
motion includes low views and different image noise. This is a protocol comparison.
Adding six level pictures while lowering to pad height (+3 s) recovered factory
1, 4, 7, 8, 9 and 17 with fixture bounds. With measured depth it recovered zero.
There is no evidence to ask for that extra movement.

In an independent render at each physical pose, **two of 50,232** stereo lower
endpoints went through the first surface. The worst excess was 1.07 m at home
and 0.46 m in the factory. Eight upper endpoints at each site fell short. Ranch
had neither error. These are nominal two-sigma intervals, never hard bounds.
The map rejects phone stereo alone for air and pad support even if future profiles
certify scale. Keep the returns for geometry, conflicts and planning.

## Error at the pad in the earlier 480-wide replay

Support uses the tap alone. Require returns well inside four quadrants of an
18–35 cm ring, consistent heights and three samples per column within 4 cm
including twice the depth sigma. A shared height shift cancels locally.
Room datum, high spots, warnings and mesh can veto.

[SpinFit](../../apps/ios/App/Drone/SpinFit.swift) fixes placement and alternates
shared depth-backed point and gravity-aligned translation/yaw fits. Include
loop matches and relative AR priors. Require 24 withheld matches in five regions
per link. Add [rigid correction envelopes](../../apps/ios/App/Drone/SpinRegistration.swift)
along verified paths, separately over the shaft and full map. Conflicts or weak
geometry leave nil. Four textured floor pictures gave 103–113 cm on the shaft
and 158–163 cm overall. The old 125 cm pair now opens zero cells.

Scale about pad A costs ε(P−A), or 1.25 cm at 1.51 m for 0.83%. Charge up to
1.76 m including boundary voxels. Yaw costs δθ × (P−camera), correlated with
translation. Focal and depth biases do not generally cancel. At 1 m off axis
0.2% focal error costs 2 mm before tap error. At 3 m a 0.5% range bias costs
1.5 cm along the ray. Shared terms never shrink with sample count.

[Forecast](../../tools/drone/phone-scan/precision.py) in cm, worst shaft corner,
largest-axis 3σ displacement including translation/yaw covariance. Ideal horizontal
25-view geometry, final pose fixed, 0.5 px/axis, AR increments 1 cm/axis and 0.2°
per half second, optional 2% depths. Follow 16 home tracks per sector at 1.6/2.4 m
or five factory tracks at 2.9 m into adjacent views. Turn closes a 0.5 m circle.
Last column adds four persistent pad patches to the 1.25 m walk. Excludes shared
biases, tilt, approach and outliers. No forecast confers permission.

| At f=264 px      | Turn | Walk 1 m | 1.25 m | 1.5 m | With four patches |
| ---------------- | ---: | -------: | -----: | ----: | ----------------: |
| Home pictures    | 5.38 |    11.45 |  11.77 | 12.14 |             10.20 |
| Home + depth     | 2.40 |     3.76 |   3.62 |  3.49 |              2.02 |
| Factory pictures | 7.82 |    13.70 |  14.02 | 14.37 |             10.84 |
| Factory + depth  | 6.53 |     8.91 |   8.55 |  8.22 |              2.99 |

At native f=1414 (1920×1440), the same last column is 9.41/0.75/9.45/1.25 cm.
Read actual intrinsics. The updated phone adapter retains up to 1920×1440 luma and
optional aligned scene depth, e.g. 256×192. A longer chord helps depth, while
losing loop closure costs pose accuracy. Do not use forecast values as bounds.

## Scale and stereo

[BENCH](BENCH.md) records DJI’s **167 × 171 × 54 mm** with guards and transceiver.
The 5 mm hull allowance gives no size tolerance. For a square-on width at range Z,
p = 1414 × 0.171/Z. Exact model and continuous edges give zero sampling error. For ±e px
per edge, worst fractional range error is 2e/(p−2e). Entries give **% / cm at 3 m**.

| Z     |  px | Rounding only (½ px) |        1 px |         2 px |
| ----- | --: | -------------------: | ----------: | -----------: |
| 1 m   | 242 |          0.42 / 1.25 | 0.83 / 2.50 |  1.68 / 5.05 |
| 1.5 m | 161 |          0.62 / 1.87 | 1.26 / 3.77 |  2.54 / 7.63 |
| 2 m   | 121 |          0.83 / 2.50 | 1.68 / 5.05 | 3.42 / 10.27 |

A 1 mm tolerance alone costs 0.59%. [ARKit traces](https://www.fpvlabs.ai/how-accurate-is-an-iphone-really)
needed factors 0.98–1.01. Check against calibrated depth or a complete profile
outline. No tolerance, hidden edge or missing floor means no check. The Neo 2
profile lacks a measured tolerance. A 10 cm height increment checks gross errors
only (±3.8% over 1.32 m with known zero), after independent shaft clearance.

[SpinPictures](../../apps/ios/App/Drone/SpinPictures.swift) uses the two-baseline,
reverse and edge checks from `165ab6ec4`. Both phones emit the same keyframes.
Fit planes from measured adjacent triangles when ARKit supplies no mesh. No plane
opens air. Disagreement with depth closes the nearer site and removes the ray.
The outline needs both guard edges, measured foreground and neighbouring floor.
Missing, partly hidden or untoleranced profiles supply no scale check. Stereo alone
has a common sigma floor of 4.5% + √2 × 2%. At 75 cm that costs **at least 11 cm**
at two sigma, 7 cm over the support test even before pose and matching. A longer
step cannot remove it. Even 27.3 cm range would be inside the stereo near limit
of 33.3 cm. Require independent metric calibration. Ask for removable texture on
blank walls and rescan moving regions after they clear.

**Closer.** The earlier THIN simulation (`ded6082d5`) blocked a 35 mm leg in 80/80 trials at 0.5 m,
70/80 at 1 m and 38/80 at 2 m. Cue a close pass where safe. For pictures, fitting one
13 px patch across a face at f = 353.5 requires Z ≤ fw/13. This tests footprint only.

| Width       | Patch limit | At 0.5 m, native / 480 px | Seen / ranged in 336 trials |
| ----------- | ----------: | ------------------------: | --------------------------: |
| Leg 35 mm   |      0.95 m |                 99 / 24.7 |                     235 / 0 |
| Shelf 18 mm |      0.49 m |                 51 / 12.7 |                     223 / 0 |
| Cord 10 mm  |      0.27 m |                  28 / 7.1 |                     223 / 0 |
| Cord 8 mm   |      0.22 m |                  23 / 5.7 |                     223 / 0 |

[Optical probe](../../tools/drone/phone-scan/closer.sh) uses THIN blur/noise, eight offsets,
three contrasts, three frames across 12/24 cm (vertical for shelf) at 0.4, 0.5, 0.8, 1, 2,
3 m plus 12 cm at 0.20/0.25 m. For 1 cm per tracker pixel, 12/24 cm spans reach
0.65/0.92 m before pose error.
Known-location contrast ≥9 twice counts as seen. New stereo must hit the object inside its
16 cm cube. Textured board 25/112, all at 2–3 m. Empty false hits 0/112. Even the near
control failed. No tested pass reliably ranged these objects. Keep exclusions.

## Suggested exclusions

1. Show the clearest picture with likely windows, glass doors, mirrors, cords, lamps and thin legs outlined.
2. Ask once per linked object, e.g. “Glass here?” with Yes / No.
3. Yes locks the exclusion. Unanswered stays closed. No only withdraws that suggestion.
4. Allow manual taps in two pictures or a whole doorway or strip through all heights.
5. Show closed air and prompt for a closer view where location is uncertain.

Use existing [guide](MISSIONS.md) pictures, up to four per call. Budget up to two calls and
$0.10 including retries from the server’s 20 calls and $1. Validate image IDs and coordinates.
Enclose both taps’ ray intersection with uncertainty, widening to a strip if ill-conditioned.
Check persistent exclusions before pad, atlas and free lookups, even after resume. Rays never erase them.

Blindly annotate synthetic and openly licensed rooms only. Hold out entire rooms, include empty
negatives. Match one-to-one per class at ≥0.5 mask IoU or ≥80% mutual line coverage within
three native pixels for cords. Report found/actual, missed and invented per picture and per
room after linking, with room-level confidence intervals and cost. No user pictures. Unmeasured
suggestions are assistance only. Unrecognised glass and thin objects remain a limit.

## Pad advice

[Forecast](../../apps/ios/Modules/DroneTrack/Sources/CTracking/Survey.hpp) both sides,
ranking the weakest of three views. Never reverse at one pad. Try at most two 45 cm
steps. Rank four 1.5 m offsets where supported. The simulator checks walkability
and may use the first accessible offset. Every move gets a new scan. The tracker
still needs 24 in five regions across three agreeing views spanning 35 cm.
Direct pad matches require ≤5 cm pose error and ≤3% range sigma.

Factory legacy starts 1–18 gave six ready. All 12 others got “Move pad” first.
Follow stayed at six. Move carried the pad 12 times, reached **17/18** (16 failed)
by shifting +1.5 m along z, with one left step on 6 and one right on 13.
Seed 16 asked again and ran out of time. The 11 s CLI trials launched **0/18**
under either policy. Follow ended 18 grounded, move 12 grounded and six blocked.
Mean time through the last answer was 47.67 s fixed or 42.21 s moving,
including 60 s timeouts. On home 1 both measured CLI modes stopped at “Check scan accuracy”.
Prior factory traces suggest the following next observations.

| Ready seed | Next evidence to seek                                                                                                                        |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 1          | 72 on-pad attempts missed the 1.92–2.08 m layer. Film opposite high obliques across the full expanded shaft (83 cm half-width in one trace). |
| 7          | 71/98 live pictures covered only four regions. Face texture in a fifth, repeat low views and cover that same high layer.                     |
| 8          | All 100 offsets were 7.54–11.82 cm. Re-establish placement close to stable corners and move the pad if the bias persists.                    |
| 9          | 90/99 covered four regions. Turn toward distributed detail and re-centre the pad (4.575 cm off).                                             |
| 17         | All 57 requests missed the 4 cm gate at 4.201–4.964 cm. Re-seat, retap close and repeat the placement pass.                                  |

## Reproduce on four cloud CPUs

Use Swift 6.2, full git history, Python 3.12 with NumPy, Pillow and PyAV. Set OUT to a new absolute folder and PHONE_TOUCH to the historical depth-x folder containing fl and fl2. Run one unit at a time.

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 SWIFT_DETERMINISTIC_HASHING=1
export PHONE_ORIGINS="$OUT/origins" PHONE_TOUCH
python3 tools/drone/phone-scan/column.py "$OUT/guard" --jobs 4
PHONE_OBJECTIONS=1 bash tools/drone/phone-scan/run.sh --filter 'pictureObjections|opticalSilence' | tee "$OUT/alarms.log"
python3 tools/drone/phone-scan/inspection_report.py "$OUT/alarms.log"
bash tools/drone/phone-scan/run.sh --filter 'inspectionMovement|denserInspection|oneClimbOneAircraft|staleOrIncomplete|changedOrExpired|launchReview|confirmationIsLimited'
swift test --package-path apps/ios/Modules/DroneKit -j 4 --no-parallel -c release --filter launchReviewInterruptedAscent
python3 tools/drone/phone-scan/column.py "$OUT/measured" --confirm "$OUT/guard" --mode measured --jobs 4 --seconds 60
for mode in pictures control; do
  python3 tools/drone/phone-scan/column.py "$OUT/$mode" --confirm "$OUT/guard" --mode "$mode" --jobs 4 --seconds 60 --reuse "$OUT/measured"
done
bash tools/drone/phone-scan/freeze.sh
bash tools/drone/phone-scan/run.sh --filter fixedTouches
```

For 15 Hz add `--review-hz 15` to both measured and pictures trials in new output directories. Keep the same guard traces. Earlier measurement and unconditional confirmation results are historical at `630821f3c`.

### Earlier trials

Swift 6.2, Python 3.12 with NumPy, Pillow and PyAV, full git history, fresh output folders.
Parked batch runs return nonzero. The paired run can be split by seed and `--only before`
or `--only shaft`. Leave reserved homes untouched.

```sh
python3 tools/drone/phone-scan/cost.py "$OUT/cost" $(seq 1 16) --jobs 4
OPENBLAS_NUM_THREADS=1 python3 tools/drone/phone-scan/precision.py
PHONE_WALK=1 PHONE_PERSON=1 PHONE_LOWER=1 PHONE_RANGE=1 bash tools/drone/phone-scan/run.sh
for response in follow move; do
  python3 tools/drone/e2e/batch.py "$OUT/$response" factory:1-18 --seconds 11 --scan-person "$response" --jobs 4
done
for mode in measured pictures; do
  python3 tools/drone/e2e/batch.py "$OUT/$mode" homes:1-16 --seconds 60 --phone-scan "$mode" --jobs 4
done
```

For the ray trace, run `PHONE_DIAGNOSE=1 bash tools/drone/phone-scan/run.sh` in a
`git archive 910c194a7` extraction. Its four old proof failures are expected. Save
stdout and supply its absolute path as `PHONE_TRACE` to the current Swift run.
