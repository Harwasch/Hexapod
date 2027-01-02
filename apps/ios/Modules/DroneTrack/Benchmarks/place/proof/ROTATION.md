# Why rotation goes silent

Diagnostic on the development sequence only. The disposable trace reproduced
all three output indices **and** the saved position and turn limits of the
merged replay. The two counts 3 and 94 are not nested. The three tracker
outputs at indices 0, 1 and 3 were correct. The instantaneous search at
index 3 was wrong (9.39 cm against an 8.54 cm limit and 5.28°). Only two
outputs coincided with right proposals. None came from accepting the
background answer to that same frame.

For each correct covered proposal, follow its source timestamp to the next
opportunity for use. Assign the first applicable obstacle exactly once.
The row about the source resection reports the largest fit per frame,
even if another criterion could independently reject it.

| First obstacle or competing path        | Count / 94 | Measured evidence                                                                                                                                          |
| --------------------------------------- | ---------: | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Ordinary tracker returned earlier       |         12 | Nine of these returned fits were themselves held                                                                                                           |
| Existing flow took priority             |          1 | 40 inliers                                                                                                                                                 |
| Ordinary scan had a winner, so no retry |         10 | Winner index 0–2, 152–401 live features, no reflection needed                                                                                              |
| Too few inliers relative to pairs       |          1 | 8 of 27, below one third                                                                                                                                   |
| Inlier floor                            |         17 | 10–13 against 14                                                                                                                                           |
| Spatial coverage                        |          5 | 3–4 cells against 5                                                                                                                                        |
| Missing corroborating view              |         11 | Eight had no other fit. At index 7 the four-cell alternative disagreed by 8.74 cm against 7 cm                                                             |
| Independent fit at source               |         21 | 13 largest fits passed count and spread but had RMS 1.502–2.006 px against 1.48. One had four cells, five had under 24 points and two had no eligible view |
| Fit across the delay                    |          9 | Seven zero-inlier fits, two RMS 1.484 and 1.566 px                                                                                                         |
| Motion veto                             |          1 | Index 218 reached a 40-inlier carried fit but failed the guide comparison                                                                                  |
| Fresh anchor                            |          4 | 240–326 inliers but RMS 1.742–1.987 px, above 1.48                                                                                                         |
| Final hold                              |          1 | Index 21 below                                                                                                                                             |
| No next frame                           |          1 | Last exposure                                                                                                                                              |

At index 21 the proposed source error was 6.5 mm and 0.60°. The search
found 90 inliers in nine cells. The independent source fit had 116 and
the transfer retained 34 of 63 over 100 ms. A new anchor had 314 inliers
and 1.418 px RMS. Quality 0.757 and position error estimate 0.0870 m gave
confidence 0.435, short of the required >0.5. The hold had zero of three
agreements. The trace cannot certify the pose that would have been published
if those checks had been bypassed.

The three wrong instantaneous proposals were stopped. Index 3 encountered
the ordinary winner veto. Indices 15 and 176 had errors 30.5 and 44.1 cm
and only eight inliers each. Many good sources were lost as well, particularly
at the independent optical fits. A correct source does not establish a
correct transfer. These observations give no basis for loosening the checks.
