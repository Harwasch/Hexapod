# Fixed camera placement evaluation

## Inputs and licences

Use only offline simulations and the following public sequences. Put the archives
in ~/.cache/tapo-bridge-tools/place-data/ as desk.tgz, room.tgz and plant.tgz.
J. Sturm, N. Engelhard, F. Endres, W. Burgard and D. Cremers, A Benchmark for
the Evaluation of RGB-D SLAM Systems, IROS 2012. All three
[TUM RGB-D sequences](https://cvg.cit.tum.de/data/datasets/rgbd-dataset)
are [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

| Archive                                                                                            | SHA-256                                                          |
| -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| [Freiburg 1 desk](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk.tgz)   | e983d6830916e66dc4a46a71368046b149b283de87769690e7aa4e0b9483530c |
| [Freiburg 1 room](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_room.tgz)   | 5ace47a1d2e53696bc939a84999293a04a7226958e848a609666691fd3cc38da |
| [Freiburg 1 plant](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_plant.tgz) | 2a5b3db30aaec442c5116fb6269f865a33f22db72263d12fff3675a0342b9bd0 |

Extract desk under that directory. The generator reads only selected members
of the other two archives. It crops, recolours, overlays and compresses query
RGB, pairs separate photos with nearest registered depth and motion capture,
and uses nominal ROS intrinsics. It excludes the 22 frames on either side
of each query from the references. These real controls use handheld Kinect
views with narrower lenses and lower viewpoints. Timing and tracking errors
remain.

The optional CPU experiment uses Potje et al., XFeat, CVPR 2024.
The [upstream implementation](https://github.com/verlab/accelerated_features)
and the [Kornia model repository](https://huggingface.co/kornia/xfeat/tree/1296058905af4117b33e252336f4efa6c01b5beb)
carry Apache-2.0. Only for that experiment, place these two files alongside
the archives. The loader verifies both lengths and SHA-256 digests before
creating an ONNX Runtime CPU session. The worker requires no weights.

| Revision 1296058905af4117b33e252336f4efa6c01b5beb                                                                                         | SHA-256                                                          |
| ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| [xfeat_backbone.onnx](https://huggingface.co/kornia/xfeat/resolve/1296058905af4117b33e252336f4efa6c01b5beb/xfeat_backbone.onnx)           | 86d7d549b380405f208933efb5202e1584d9762f3a72e06e7ed81ca1436972e0 |
| [xfeat_backbone.onnx.data](https://huggingface.co/kornia/xfeat/resolve/1296058905af4117b33e252336f4efa6c01b5beb/xfeat_backbone.onnx.data) | d4498528d37bf7c737cce9c135f9b0340d828bab7dc808339e50553ac8c1b7d9 |

## Frozen split and scoring

From tools/live, run `heavy python -m sim.placement` with argument
`development`, `desk` and `final` in separate invocations. Only public or
generated photos, T2 data and three analysis samples per query are needed.
No live input or saved video is involved.

Development consists of 31 cases from rooms 7583, 9019, 9726 and 6152
and desk views 146, 358 and 477. The 24 final cases use rooms 3417 and
2604 with changed layouts, new mounts and moving foliage during the burst,
plus room and plant views 113, 324 and 530. Each simulated room has two
mounts with day, main and IR profiles plus a front-of-sofa query against
a reverse sweep. Two wrong-room controls swap simulated rooms with similar
geometry. Two wrong-place controls pair simulated and Kinect scenes.
Any registration of a mismatched pair is wrong. Else require position error
at most 2 cm AND rotation error at most 0.5 degrees. Count every lost
result as not sure. A single wrong registration fails a method.

The rendered set covers high downward mounts, wide fields, plain walls,
small details, repeated textures, furniture changes and alternate lighting.
Odd seeds see eight forward photos and even seeds only three with lower
contrast. Other photos primarily see side walls. Warm handheld 960×540
photos at 1.4–1.7 m have 160×120 noisy depth, holes and a warped edge.
Reverse scans face away from the feature wall with missing lower depth.
Cool fixed cameras have burned-in time and logo, overscan and Brown–Conrady
distortion, 247 or 287 px focal length at width 640. Each simulated burst
has 30 H.264 frames at 15 fps, targeting 448 kbit/s at 640×360 or
2400 kbit/s at 2304×1296. IR illumination and lens coefficients are models.
There is no device-specific optical calibration here.

## Protocol

Use a fresh process per method and `heavy python -m sim.place_bench MODE --final`.
Use four CPU cores and 4 GiB total or less, single-threaded BLAS and OpenCV.
Time starts after decoding the T2 inputs. It includes building the index,
preparing selected references, model initialization, virtual views and
solving as applicable. Peak RSS covers the process including loaded data.
This excludes network, periodic worker scheduling and simultaneous scene
services. All trials are cold starts without a daytime anchor or known lens.

- `base` follows the release solver with 12 uniformly sampled photos.
- `m` applies the common Tapo overlay masks and stricter confirmation below.
- `c` tests a count against independent uniform clutter within 4% of the
  image. Require 16 occupied 8 px cells and 16 occupied 4 cm voxels.
  Charge six correspondences for fitting, then require a binomial tail
  below 1e-6 after a million-trial correction. Repeated structure violates
  independence. This screen cannot guarantee the false-positive rate.
- `a` ranks all eligible phone photo keyframes by ORB votes and selects 12.
- `d` adds a joint RANSAC seed from views with six or more matches,
  deduplicating query cells. Release refinement already pools strong views.
- `b` uses reciprocal XFeat descriptors with cosine similarity at least 0.82.
- `e` extends the existing depth lift with native 3×3 support, border
  exclusion and local inverse-depth tangents.
- `f` adds up to eight 2.65 m high wall or corner proposals textured from
  the best aligned scan photo. Only original photos can confirm a pose.
- `cadbef` combines all six, with SIFT alongside XFeat. The proposed worker
  uses `cade`, selected on development before the final run.

All candidates include `m`. Preserve the 2 px support radius, 1.5 px RMS,
4% hull, 0.0025 m² minimum covariance eigenvalue, front-facing points,
lens limits, patch and day/night checks. Require a monotone radial map,
at least 16 supporting patches in each of two phone views separated by
at least 30 cm, a final update within 0.3 cm and 0.05 degrees and three
local position standard deviations within 2 cm. Local uncertainty omits
systematic scan errors.

## Stationary cameras and CPU

The placement worker belongs to one scene. It indexes up to 12 new phone
photo revisions per tick and waits for indexing to finish before retrieving
Tapo views. Each immutable revision gets one ORB description. Only shortlisted
photos need SIFT. Standard and wide cameras share keypoints and descriptors,
with depth support and patch geometry cached separately for each mask.
The in-memory cache keeps at most 8 MiB of pending T2KF data and 36 full
views. Evicted views retain compact features and can reload grayscale
texture from the existing preview. Compact data grows with the number of
active revisions. Removed versions are purged and an empty roster of mounts
releases the cache. No local disk cache is used.

An unchanged failed view retries after 60, 120, 240, 480 and then 900 s.
The normal four-second worker tick still checks scan metadata and burst
motion. The worker skips fusion, retrieval, matching and refinement while
waiting. New or removed phone keyframes clear the delay. A changed burst
uses the existing thumbnail motion test, so a gap by itself does not
reset the delay. Camera mode, explicit lens and mount changes are handled
per sensor. Successful placement clears its failure history. The separate
one-minute report limit also applies to immediate retries.

To measure the stationary case, run sim/place_cost.py with the tested
tools/live directory on PYTHONPATH and the development desk inputs in the
cache. The runner feeds the three distinct desk queries against one scan,
using repeated burst means between the original endpoints. In-memory
responses replace all networking. It runs the actual placement tick,
including scan lookup, reference preparation, burst fusion, solving,
history suppression and draining the diagnostic queue. It advances only
the four-second sleep on a virtual clock. Input delivery, video decoding,
continuous frame ingestion and other scene services are outside the timer.
It checks that the cameras stay lost and prints aggregate counts and costs.
Use --seconds to set the duration. The optional --warm excludes one
initialization tick to continue a steady release interval. Never use
--warm to reset a backoff series.

## Requesting another attempt

The editor saves a manual pose. Only another manual save can replace
it. An automatic score cannot be compared with a hand placement, which
normally has quality zero. The API checks the current version under the
sensor lock and returns the saved calibration to automatic writers.
A failed check, a retry, a forced lens change or a new video size cannot
erase it. Equal-aspect frames use the scaled lens and the same analysis
size. A different crop cannot project with that lens. Keep the anchor
until the original shape returns.

A coherent shift against the saved version’s reference frame or switching
a fixed browser camera to moving sends a version-checked `T2/moving`
observation. The API copies the manual calibration into a new version
with registration `drift` and reason `Camera moved`. Its pose and lens
remain readable in the editor. Projection, fusion and Draw skip the
placement until the owner saves a new pose. The next frame then becomes
the reference for that version.

For a stuck Tapo, an owner can use the existing authenticated
`PUT /api/v1/scenes/{scene}/sensors/{sensor}/calibration?expectedVersion={version}`
with the current lost calibration's intrinsics and pose, quality 0,
registration `lost` and method `T2/retry`. Use the current version to avoid
overwriting a concurrent edit. The next available sample bypasses backoff,
and the worker replaces the request with its normal calibration result.
The same request hands a hand-placed camera back to the automatic search. It
needs the current version and is ignored from a service token. The hand
placement stays in the history.
There is no new web control. Forced mount and lens changes, new scan
revisions and measured changes to the stationary view also wake the worker.
The one-minute diagnostics delivery limit remains independent.

## Reading retrieval diagnostics

Use the owner-authorized sensor placement-attempts endpoint. On Tapo the first
scan step gives the number of indexed photos searched in `photos`. The next
scan steps give zero-based shortlist rank in `iteration`, zero-based ordinal
among eligible photos sorted by ascending version in `view`, and `success`
for usable references. The last scan step counts usable photos. Photo matches,
coarse inliers and refined support use the same scan ordinals. View -1 is the
pooled trial. When the 128-step limit is reached the trace can omit focal
trials but preserves the best coarse inlier count per tested view.
