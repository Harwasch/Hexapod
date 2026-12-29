# Public image checks

Use [TUM RGB-D](https://cvg.cit.tum.de/data/datasets/rgbd-dataset)
by J. Sturm, N. Engelhard, F. Endres, W. Burgard and D. Cremers (IROS
2012), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The two additional development sequences are
[xyz](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_xyz.tgz)
and [desk2](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk2.tgz).
Their archive SHA-256 digests are
`a0236d97b8c30cd93b653656d2b6c293ff7c982a4130ef2a1a8beecdb124ef98` and
`a569e4cb453a3cd9285bc985fcb109e65f055c75b33a4b155acd9a68d96b77d2`.
See [the original protocol](placement.md) for room and plant. Archive
paths follow that protocol. With an archive in cache use
`python -m sim.real_pairs --extract --matches xyz` then remove the archive.
Keep only the named samples. For subsequent use omit --extract.
For new sequences sample every 19th frame from 15, reserving queries
at 19%, 49% and 81% of the first 600 frames (or the sequence length
less 15 if shorter), excluding references within eight frames of each query.
Queries are cropped, recoloured, overlaid and compressed. See
`python -m sim.worker_replay cases xyz-114` for an offline worker solve.

## Person rule and depth

Label a positive visually matchable when the union of reference views
covers at least half the valid query depth and a quarter of the whole
image. This is a geometric proxy for human recognition, without a human
panel. Compute it before running localization on new data. Labels on old
queries are retrospective. Reproject query depth in world space at the
160×120 grid resolution, requiring positive depth, inclusion in at least
one reference and axial agreement within 75 mm. This diagnostic threshold
does not participate in the solver. Wrong pairs have no shared geometry.
The median absolute depth difference on agreeing projections (mm) includes
motion capture, timestamp alignment, parallax, calibration and sampling
error. It is conditional on agreement and cannot isolate sensor noise.

Sum distinct per-photo SIFT correspondences across the retrieved photos.
Compare each lifted point with its assigned query point using ground truth
and [nominal registered intrinsics](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats).
The 2 px and 5 px columns are nested. Counts include observations of the
same landmark in different photos. They are estimates, especially near
occlusions and during motion. The coverage column is the convex hull
percentage of the best single photo's 5 px correspondences.

| Query     | Full % | Valid % | Person |   mm | Matches | 2 px | 5 px | Coverage % | Stop                                                                |
| --------- | -----: | ------: | ------ | ---: | ------: | ---: | ---: | ---------: | ------------------------------------------------------------------- |
| room 113  |   60.2 |    79.6 | yes    | 14.2 |     365 |    6 |   13 |       24.4 | 16 coarse at best, refinement lost support                          |
| room 324  |   27.8 |    34.3 | no     | 40.4 |     264 |    0 |    0 |          0 | 12 coarse, insufficient count                                       |
| room 530  |   16.6 |    18.2 | no     | 35.8 |     218 |    0 |    0 |          0 | zero coarse                                                         |
| plant 113 |   61.8 |    76.0 | yes    | 22.1 |     457 |    9 |   49 |       25.6 | prior stopped at 0.0010 m², shipping solver reached patch rejection |
| plant 324 |   70.2 |    79.2 | yes    | 21.3 |     508 |    3 |   63 |        8.8 | 122 patches, position sigma 8.52 mm                                 |
| plant 530 |   78.7 |    92.0 | yes    | 17.3 |     447 |   22 |  104 |       23.8 | 239 patches, position sigma 10.79 mm                                |
| xyz 114   |   81.1 |    99.7 | yes    | 16.2 |    2832 |  587 | 1801 |       60.8 | spread                                                              |
| xyz 294   |   84.1 |    99.2 | yes    | 10.8 |    1551 |  178 |  951 |       50.9 | spread                                                              |
| xyz 486   |   72.9 |    98.6 | yes    | 15.7 |    1989 |  391 | 1500 |       35.6 | spread                                                              |
| desk2 114 |   87.2 |    98.5 | yes    | 32.6 |     711 |   43 |  194 |       32.7 | spread                                                              |
| desk2 294 |   76.0 |    94.0 | yes    | 25.3 |     441 |    5 |   67 |        9.5 | patch update 1.19°, 73/193 inliers                                  |
| desk2 486 |   85.6 |    99.1 | yes    | 11.9 |     850 |  152 |  446 |       45.7 | spread                                                              |

All six new development controls abstained. The five spread failures
had fixed-lens support with minimum covariance eigenvalues around
0.0013–0.0018 m² against 0.0025 m² required. The patch position sigma
limit is 6.67 mm. Large 2D extent can coincide with a nearly planar desk.
Better matches must include different depths as well as more of the image.
There is no change to the 4% coverage, spread or uncertainty tests.

## Rejected plant poses

The offline SIFT probe `python -m sim.plant_probe` observes each failed
iterate before the solver discards it, then converts camera extrinsics
to the place convention and compares against the motion-capture pose.
The lost calibration's identity placeholder has no role. This diagnostic
uses no learned matcher. The nominal pose target is 2 cm and 0.5°.

| Plant | Shipping SIFT, cm / degrees | Stop                               | Experimental SIFT, cm / degrees | Stop                                     |
| ----- | --------------------------- | ---------------------------------- | ------------------------------- | ---------------------------------------- |
| 113   | 26.92 / 3.72                | 51 of 112 final patches, below 60% | 4.55 / 1.53                     | 43-inlier joint refinement failed spread |
| 324   | 19.98 / 2.25                | 9.76 mm position sigma             | 43.39 / 4.91                    | 8.52 mm position sigma                   |
| 530   | 20.37 / 5.55                | 10.79 mm position sigma            | 20.37 / 5.55                    | 10.79 mm position sigma                  |

The experimental 113 run had no winning trial. Besides its only
jointly refined trial, the two pooled fixed-lens candidates stopped at
44.04 cm / 2.22° (68 inliers) and 81.22 cm / 2.00° (65 inliers).
Every measured candidate missed the target. The 4% coverage and all
other checks remain in force. No substitute confirmation is justified.
In the preceding SIFT regression both wrong-room and both wrong-place
pairs stayed uncertain with and without the prior. Those results give
no evidence about any corrected learned combination.
