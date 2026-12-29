# Placement matchers on development data

Local experiment only, based on shipping commit 5853b6905. No matcher selected for service use.
No new holdout was created or run. The historical XFeat 0/24 and six-way rows are **VOID**.
The old grids put the same object at very different pixel scales. Any future fixed-XFeat
combination needs an independent frozen set scored once.

**All four matchers placed the same six simulated feature-wall queries.**
Both reverse views and all six real queries stayed uncertain with every matcher.
All six real development queries met the pre-solve overlap proxy for a
visually matchable scene. None yielded an accepted pose. Additional matches
did not resolve the depth constraints, uncertainty or patch disagreement.

## Comparison

Each kind shows **mean distinct correct query pixels / mean convex hull area**.
Two wall mounts share the simulated three-visit development scan for each stream mode.
Two other mounts look away from the feature wall. The last two columns of query kinds
cover three real public queries apiece. Outcomes are correct / not sure / wrong over 14
attempts at 2 cm and 0.5°. Costs are means per attempt and maximum resident memory.
Licence entries give code / exact weights. Pinned links appear below.

| Matcher            |    Stream2 day |    Stream1 day |             IR |      Reverse |             xyz |          desk2 | Wall s | CPU s | Peak MiB | Outcomes |                         Licences |
| ------------------ | -------------: | -------------: | -------------: | -----------: | --------------: | -------------: | -----: | ----: | -------: | -------: | -------------------------------: |
| Release SIFT       | 174.0 / 26.05% | 193.0 / 24.48% | 136.5 / 25.22% | 21.5 / 4.28% |  375.3 / 57.69% | 121.7 / 53.88% |   2.55 |  2.55 |    522.9 |    6/8/0 |                Apache-2.0 / none |
| Scaled XFeat       | 510.0 / 26.43% | 508.5 / 26.29% | 474.0 / 25.43% |  6.0 / 0.68% | 1058.7 / 77.35% | 539.7 / 65.73% |   1.98 |  1.98 |    500.9 |    6/8/0 |          Apache-2.0 / Apache-2.0 |
| SIFT + LightGlue   | 160.0 / 26.42% | 168.0 / 26.68% | 161.0 / 28.16% | 32.0 / 6.79% |  414.3 / 68.29% | 262.0 / 69.64% |   8.65 |  8.63 |    753.8 |    6/8/0 |          Apache-2.0 / Apache-2.0 |
| ALIKED + LightGlue | 182.0 / 23.67% | 199.0 / 24.75% | 205.5 / 26.02% |  0.0 / 0.00% |  336.7 / 64.02% | 240.7 / 59.68% |  12.93 | 12.90 |   1750.6 |    6/8/0 | BSD-3-Clause + Apache-2.0 / same |

For the main stream2 day target, scaled XFeat increased mean distinct support from
174 to 510 while hull area grew from 26.05% to 26.43%. Many extra points lie within
the same boundaries. The hull includes untextured interior and conveys no depth
information. For example, all three xyz queries have high overlap with the scanned
desk, but many correspondences occupy one surface. XFeat improved
after shrinking the 960-wide phone inputs to 480 pixels and transferring the
pixel centres back to native depth before lifting. The cosine threshold stayed 0.82.
The 640-wide TUM inputs are unchanged.

### How to read the costs

These are isolated process measurements under heavy restricted to four CPUs
(400% outer quota), single-thread OpenCV, BLAS and PyTorch, CPU only.
The combined address-space budget was 4 GiB. ALIKED could not allocate a
large feature map within a concurrent 2.25 GiB share and ran alone under
4 GiB. The other three methods ran successively under 1.75 GiB.
No other Fly services were simulated. A fit in isolation gives no guarantee
of memory headroom alongside the other workers. A fresh process per method
includes initialization on its first query, then reuses the model. The clock
includes input decode, indexing every photo, retrieval, preparing the top 12,
matching and pose checks. It excludes network, subsequent truth scoring and
the worker's backoff. These runs deliberately rebuild scan features for every
case. They do not represent cached service latency.

### Per-kind wall seconds / CPU seconds

| Matcher            |   Stream2 day |   Stream1 day |            IR |       Reverse |         xyz |       desk2 | First attempt wall s |
| ------------------ | ------------: | ------------: | ------------: | ------------: | ----------: | ----------: | -------------------: |
| Release SIFT       |   3.50 / 3.50 |   3.40 / 3.40 |   3.40 / 3.40 |   2.83 / 2.83 | 1.72 / 1.71 | 1.42 / 1.42 |                 3.35 |
| Scaled XFeat       |   2.65 / 2.65 |   2.54 / 2.54 |   2.52 / 2.52 |   1.82 / 1.81 | 1.58 / 1.58 | 1.33 / 1.32 |                 2.62 |
| SIFT + LightGlue   | 11.23 / 11.11 |   9.68 / 9.66 |   9.28 / 9.28 |   8.04 / 8.03 | 7.78 / 7.77 | 7.11 / 7.10 |                12.02 |
| ALIKED + LightGlue | 17.50 / 17.39 | 15.74 / 15.73 | 16.08 / 16.06 | 14.41 / 14.40 | 8.84 / 8.83 | 9.01 / 9.00 |                18.39 |

### Per-query correct pixels / hull

Only the fused frame is scored. Positive-depth 3D points from the reference
must reproject to within 5 px of the assigned query position. The query model
uses the simulated distortion and exact pose, or nominal registered TUM
intrinsics and nearest motion-capture pose. Each rounded query pixel is counted
once across retrieved views. Hull area is measured at subpixel precision as
a fraction of 640×360. These are geometric proxies for visual matches.
Tracking, calibration, timestamp and depth errors affect the real data.
The SIFT and XFeat solves also see burst endpoints. LightGlue uses the fused
frame, taking up to 768 spatially distributed keypoints per side. All four
use the shipping mask, retrieval and geometric checks, without the lens prior.

| Development case   |           Release SIFT |           Scaled XFeat |       SIFT + LightGlue |     ALIKED + LightGlue |
| ------------------ | ---------------------: | ---------------------: | ---------------------: | ---------------------: |
| visits7093-2       | 174 / 25.19% (correct) | 402 / 24.33% (correct) | 143 / 24.72% (correct) | 149 / 20.41% (correct) |
| visits7093-2b-day  | 174 / 26.92% (correct) | 618 / 28.53% (correct) | 177 / 28.12% (correct) | 215 / 26.93% (correct) |
| visits7093-2-main  | 195 / 22.11% (correct) | 407 / 23.32% (correct) | 153 / 25.17% (correct) | 167 / 20.83% (correct) |
| visits7093-2b-main | 191 / 26.85% (correct) | 610 / 29.26% (correct) | 183 / 28.19% (correct) | 231 / 28.68% (correct) |
| visits7093-2-ir    | 136 / 23.78% (correct) | 374 / 23.58% (correct) | 148 / 28.35% (correct) | 177 / 22.69% (correct) |
| visits7093-2b-ir   | 137 / 26.66% (correct) | 574 / 27.28% (correct) | 174 / 27.96% (correct) | 234 / 29.36% (correct) |
| visits7093-1       |      20 / 6.05% (lost) |       0 / 0.00% (lost) |     25 / 10.42% (lost) |       0 / 0.00% (lost) |
| visits7093-3       |      23 / 2.50% (lost) |      12 / 1.35% (lost) |      39 / 3.16% (lost) |       0 / 0.00% (lost) |
| xyz-114            |    479 / 67.03% (lost) |   1109 / 70.66% (lost) |    403 / 68.41% (lost) |    392 / 65.18% (lost) |
| xyz-294            |    305 / 63.16% (lost) |   1219 / 82.30% (lost) |    488 / 65.98% (lost) |    316 / 59.59% (lost) |
| xyz-486            |    342 / 42.88% (lost) |    848 / 79.10% (lost) |    352 / 70.48% (lost) |    302 / 67.28% (lost) |
| desk2-114          |    107 / 57.04% (lost) |    398 / 66.70% (lost) |    288 / 72.58% (lost) |    299 / 67.17% (lost) |
| desk2-294          |     44 / 49.23% (lost) |    332 / 58.80% (lost) |    152 / 66.84% (lost) |     94 / 56.65% (lost) |
| desk2-486          |    214 / 55.37% (lost) |    889 / 71.69% (lost) |    346 / 69.51% (lost) |    329 / 55.21% (lost) |

### XFeat controls

On xyz 15, 34 and 53 all 1,800 indices matched themselves per frame.
Translating by (7, 5) px retained 1,026/1,316, 1,002/1,306 and 1,052/1,335
reciprocal matches within 2 px. At a 19-frame baseline, respectively
275/733, 457/727 and 331/562 projected within 5 px. On the original feature-wall
development mount, native XFeat had 10 correct matches covering 6.35% in
its best single photo before pixel deduplication. Scaled XFeat had 186
covering 18.11% in the corresponding single-photo comparison. The main
table uses the union with deduplication.

## Plant forensics (separate SIFT-only diagnosis)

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

## Licence and artifact verification

The model files were checked against fixed digests before inference. Sources
and original weights are licensed for commercial use under the linked terms,
including attribution, notice and redistribution conditions. No SuperPoint
files or weights are involved.

The files stay outside the repository under
a local data cache. Matchers do not download
anything at runtime. The code checks sizes and SHA-256 before loading
model artifacts. All tensor loads are on CPU with weights-only loading
and strict model state validation.

- Release SIFT uses [OpenCV](https://github.com/opencv/opencv/blob/5.1.0/LICENSE)
  under Apache-2.0. The wheel and hashes are pinned in the live lockfile.
  It uses no neural weights.
- [XFeat](https://github.com/verlab/accelerated_features/blob/e92685f57f8318b18725c5c8c0bd28c7fe188d9a/LICENSE)
  and [the exact Kornia export](https://huggingface.co/kornia/xfeat/tree/1296058905af4117b33e252336f4efa6c01b5beb)
  are Apache-2.0. Both graph and external tensor hashes are in
  [the original protocol](placement.md).
- [LightGlue code and pretrained weights](https://github.com/cvg/LightGlue/tree/5a650c444718caffc2669dc0094cde908f42dd73#license)
  are Apache-2.0. Only the SIFT and ALIKED matcher assets from
  [v0.1_arxiv](https://github.com/cvg/LightGlue/releases/tag/v0.1_arxiv)
  are used. Neither experiment loads SuperPoint.
- The ALIKED extractor source has its own BSD-3-Clause header. The
  [N16 checkpoint](https://github.com/Shiaoming/ALIKED/blob/683d7c65197395c0b3f01ebe76e1084a27e73a65/models/aliked-n16.pth)
  is distributed in the [BSD-3-Clause repository](https://github.com/Shiaoming/ALIKED/blob/683d7c65197395c0b3f01ebe76e1084a27e73a65/LICENSE)
  without a separate model restriction. These licences permit commercial
  use subject to their terms, including applicable notice obligations.

| File at pinned source or release                                                                                                    | SHA-256                                                          |
| ----------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| [lightglue.py](https://raw.githubusercontent.com/cvg/LightGlue/5a650c444718caffc2669dc0094cde908f42dd73/lightglue/lightglue.py)     | dcb75b9cad1985c5e7a537c512d4318d47fbcc99df75b39a513de60e027c039f |
| [utils.py](https://raw.githubusercontent.com/cvg/LightGlue/5a650c444718caffc2669dc0094cde908f42dd73/lightglue/utils.py)             | 82c7336f56853e26bd0a7cf69e1706f32910d9ac53a059e19820e0a8a7ccaa8a |
| [aliked.py](https://raw.githubusercontent.com/cvg/LightGlue/5a650c444718caffc2669dc0094cde908f42dd73/lightglue/aliked.py)           | bf579653b2d1b5b4d0c88cefd87113b4ea8ce1ad094fa07e2db41c9bc47b178e |
| [aliked-n16.pth](https://raw.githubusercontent.com/Shiaoming/ALIKED/683d7c65197395c0b3f01ebe76e1084a27e73a65/models/aliked-n16.pth) | 5be8704840ed662d9d8c561bf7279c222092674e7eb05fd0feab94899e9d82f2 |
| [sift_lightglue.pth](https://github.com/cvg/LightGlue/releases/download/v0.1_arxiv/sift_lightglue.pth)                              | 5b52b8d9982d43532dc042606b346bb9594c9f5a4bd6f64362c63866287b4ac0 |
| [aliked_lightglue.pth](https://github.com/cvg/LightGlue/releases/download/v0.1_arxiv/aliked_lightglue.pth)                          | d975e965b105311a6143194852297dff4f02aea5cc2e10cecfed966ca0e22503 |

LightGlue code revision 5a650c444718caffc2669dc0094cde908f42dd73.
The release tag v0.1_arxiv resolves to c91eb892b799fa607523879d18f9ec4fe76194a5.
The SIFT matcher is asset 131252238 and ALIKED matcher is asset 131252166.
The ALIKED detector weights are the actual N16 file in the original repository
at 683d7c65197395c0b3f01ebe76e1084a27e73a65. The detector source retains its
BSD notice. The exact XFeat export revision is 1296058905af4117b33e252336f4efa6c01b5beb.
The two XFeat files are the complete ONNX graph and external parameters.

| Artifact                                                                                                                                                                                                                                                                                        |                                                          SHA-256 |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------: |
| [xfeat_backbone.onnx](https://huggingface.co/kornia/xfeat/resolve/1296058905af4117b33e252336f4efa6c01b5beb/xfeat_backbone.onnx)                                                                                                                                                                 | 86d7d549b380405f208933efb5202e1584d9762f3a72e06e7ed81ca1436972e0 |
| [xfeat_backbone.onnx.data](https://huggingface.co/kornia/xfeat/resolve/1296058905af4117b33e252336f4efa6c01b5beb/xfeat_backbone.onnx.data)                                                                                                                                                       | d4498528d37bf7c737cce9c135f9b0340d828bab7dc808339e50553ac8c1b7d9 |
| Local register/xfeat.py, 64118c417bf6425293bad4325da51c2f61d68b49                                                                                                                                                                                                                               | ce652890ff57d4d7c9cd0ba9c709312f2cce98820d313de95157d77242a40ae8 |
| Local sim/learned_pairs.py, cf6b5fa83b5fec55d6aa0cf9099664976b749278                                                                                                                                                                                                                            | ff8e091010b414430ff1c254eabb8abbadfb2fa55c02a0f5e64b4b62527db392 |
| [onnxruntime-1.26.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl](https://files.pythonhosted.org/packages/7c/43/2a4e04f8dbeffad19bbcced4bcd4289bf478921518437404d6b92bdf213b/onnxruntime-1.26.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl)                     | 9b6dd70599005bd1bf29779f04a91978b92b5e719c11a20068a8f8e535f725b6 |
| [opencv_python_headless-5.1.0.95-cp37-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl](https://files.pythonhosted.org/packages/37/63/6f18cf6b25aca818c5432317f9c9db3ee87d9f03d576d1e5953910429be3/opencv_python_headless-5.1.0.95-cp37-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl) | 93cc83677f07791a9d3284bb6b9bbf7c2ffcca05aabcee239e68ca4abaf50aa1 |

ONNX Runtime uses the [MIT licence](https://github.com/microsoft/onnxruntime/blob/v1.26.0/LICENSE).
The LightGlue experiments used CPU PyTorch 2.7.1, torchvision 0.22.1 for
ALIKED, and Kornia 0.8.1. The optional dependencies were outside the checkout.
The XFeat implementation uses the ONNX export, without executing a separate
upstream network checkout.

## Data and reproduction

[J. Sturm et al., TUM RGB-D benchmark](https://cvg.cit.tum.de/data/datasets/rgbd-dataset),
IROS 2012, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
All public inputs use Freiburg 1. The query crops have simulated exposure,
overlays, noise and video compression. Plant is used only for SIFT diagnosis.
The three-visit scene and its camera modes are synthetic.

| Sequence                                                                                |                                                  Archive SHA-256 |
| --------------------------------------------------------------------------------------- | ---------------------------------------------------------------: |
| [xyz](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_xyz.tgz)     | a0236d97b8c30cd93b653656d2b6c293ff7c982a4130ef2a1a8beecdb124ef98 |
| [desk2](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk2.tgz) | a569e4cb453a3cd9285bc985fcb109e65f055c75b33a4b155acd9a68d96b77d2 |
| [plant](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_plant.tgz) | 2a5b3db30aaec442c5116fb6269f865a33f22db72263d12fff3675a0342b9bd0 |

The post-edit tools/live gate passed Ruff, formatting (209 files), mypy
(203 source files), and pytest (500 passed, 2 skipped in 162.75 seconds).
The public-data and whitespace checks passed across the branch history.
Only tools/live changed on this branch. No API or contract changes.
