# Room photographs and overview missions

Simulation only. Companion to [the room plan](ROOM-PLAN.md) and [Missions](MISSIONS.md).

## Buy the first pair everywhere first

Keep the first loop intact. Pair 3D patches with Surface's field of view, incidence, range and 15° baseline. For close work, take the highest upward hint per horizontal bin. For a vector **d** from the patch to the camera, require |**d**|² / (2112 **n**·**d**) ≤ 0.0025 m/pixel. Reproject earlier cameras after each rebuild. Prefer completing a pair to starting one, weight the pair by 1 + sin(angle), weight overlap by 1 + the fraction of close targets shared with the preceding candidate, and discount by predicted smear above one pixel. A wider baseline helps depth, while extreme changes lose correspondence. The overlap heuristic applies during selection. Route shortening can separate those neighbours, and the independent scorer still decides the result.

Use the actual exposure when available. The assumed shutter comes from the simulator's Optics. At image centre for a rectilinear lens with focal length f = 0.55 × 3840 = 2112 pixels, blur in pixels is approximately f × exposure × (sideways speed / optical depth + absolute angular speed). Each column below spends the entire one-pixel allowance on one motion.

| Light    | Exposure |  0.5 m |    1 m |    2 m |    3 m |       Turn at any depth |
| -------- | -------: | -----: | -----: | -----: | -----: | ----------------------: |
| Dim      |   1/30 s | 0.0071 | 0.0142 | 0.0284 | 0.0426 |  0.0142 rad/s (0.81°/s) |
| Room     |  1/120 s | 0.0284 | 0.0568 | 0.1136 | 0.1705 |  0.0568 rad/s (3.26°/s) |
| Daylight |  1/800 s | 0.1894 | 0.3788 | 0.7576 | 1.1364 | 0.3788 rad/s (21.70°/s) |

Speeds are m/s. Halve each allowance if sharing the pixel equally. At the simulated 480-pixel tracker resolution the limits are eight times larger. Corners can smear faster. Rolling shutter and focus need separate checks. During a fast leg use the live feed for tracking and proof. Charge a detail stop until measured motion and yaw plus tilt settle, or skip on timeout. The harness scores geometrically visible pairs even when a 4K picture would blur. The percentages do not certify sharp files.

## One battery in a hall or on the ranch

Fit the grade through the measured pad to upward returns, successively rejecting residuals above 35, 12 and 6 cm. Set a coarse downward strip height of up to 9 m above that plane, clipped below the ceiling. Compare both axes, signs and sides. Space exposures by 0.45 times height, adjacent rows by 1.1 times height. Carry the original parcel, exclusions, return and fine air proof throughout. Stop extending the prefix as soon as its return plus touchdown and survey allowance would exceed the budget. Repeat from another confirmed launch if a wire cuts the site. Quote coarse horizontal pairs first. The 5 m 3D scorer misses distant ground even when it meets 1 cm/pixel.

After the overview the mission guide gets **proposals**. Example of the information on one card, with illustrative numbers only.

| Field    | Example                                                                               |
| -------- | ------------------------------------------------------------------------------------- |
| Identity | Mission revision 17, map revision 41, area machine-row-2                              |
| Area     | Highlighted AreaProposal outline in mission metres, source, height band and error     |
| Reason   | Oblique overview only. Back faces lack a pair and labels miss 2.5 mm/pixel.           |
| Cost     | 2 batteries, 13 airborne minutes, including returns. Aisle clearance still uncertain. |
| Question | “The machine row?” with Yes, Skip, Don't ask                                          |

Derive cost by partitioning the remaining selected views into closed routes with current proof, speed, exposure and reserve costs. Sum their durations and count the routes. Show unknown when a safe return cannot be priced. Invalidate the quote after a map, launch or mission change. A yes on the displayed outline follows the existing person confirmation path. Set scan and order to selected regions for the detail pass. Preserve mayFly, avoid, launches and the lower height limit. Check the whole swept path again. Silence and Skip buy no detail. A doorway remains a separate “Scan this room too?” proposal. Test stale cards, partial selection, exclusions and silence by asserting no extra detail destinations and no new flight permission.
