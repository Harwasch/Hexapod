# Development matcher comparison

This CPU experiment uses the [three-visit development scan](placement-followup.md)
and the [public xyz and desk2 sequences](real-pairs.md). None of the
earlier frozen queries are eligible. No learned method is enabled in the
worker. Any later selection needs a separate new evaluation.

## What is measured

From tools/live, prepare the development inputs with `python -m sim.visits`
and `python -m sim.real_pairs xyz desk2` after placing the licensed inputs
in the external cache as described in the linked protocols. Use
`python -m sim.learned_pairs variants` to make additional camera modes
and the opposite wall mount in the same room. Run
`python -m sim.learned_pairs METHOD` in a fresh process for each of
`sift`, `scale`, `glue` and `aliked`. The historical `native` mode is
only for diagnosing the scale bug. Use one OpenCV thread and one BLAS
thread. The two LightGlue experiments need CPU PyTorch 2.7.1. ALIKED
also uses torchvision 0.22.1 and Kornia 0.8.1.

Compare the same 12 retrieved images per query. Use the release SIFT
solver settings from 5853b6905, with overlay masks, the native depth
support filter, the chance screen and the pooled seed. Leave the
experimental lens and visit priors off for all four rows. SIFT and XFeat
can use both temporal endpoints during placement. LightGlue pairs only
the fused query. LightGlue uses up to 768 features per image, with
response-ranked sampling round-robin across 8×6 cells. SIFT inputs to
LightGlue use RootSIFT, OpenCV keypoint sizes and orientations in radians.
ALIKED uses N16 with original image coordinates. Scaled XFeat reduces
phone images larger than 640 on the long edge to 480, then transfers
pixel centres back before lifting to 3D. Its cosine threshold stays 0.82.

Score the fused query alone for correspondence counts. Require a
positive camera depth and reprojection error strictly below 5 px using
the query pose and projection model, including the simulated radial and
tangential distortion. Count each rounded query pixel once across the 12
photos. Compute the convex hull of those subpixel observations as a
percentage of the 640×360 image. A hull can span empty regions. These
are geometric proxies for match correctness. In particular, native depth
and nominal calibration errors can displace a correct visual match.
The probe also reports the best single photo by correct pixel count.

The clock starts before loading the first model and includes fixture
decode, retrieval index, reference preparation, matching, pose estimation
and patch checks. Each new query rebuilds the index. Process peak RSS
includes the model, fixtures and scoring. Wall and CPU times exclude the
subsequent ground truth scoring and all network activity. These are
offline per-attempt costs. The worker cache and backoff are outside
this comparison.

## Code and weight provenance

The files stay outside the repository under
`~/.cache/tapo-bridge-tools/place-data/`. Matchers do not download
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

## XFeat controls

Use uncompressed xyz images 15, 34 and 53. Extract from the central 360
rows in grayscale with no overlays or mask. Each self-match returned
1,800/1,800 identical indices. Use an affine translation by (7, 5) with
zero border. Within two pixels of this translation, the reciprocal
matches at cosine 0.82 gave 1,026/1,316, 1,002/1,306 and 1,052/1,335.
Then use the native-depth reference from the full image and the same
crop as query. Counts within five pixels of the pose projection were
822/854, 820/863 and 903/945. Advancing the query 19 frames gave
275/733, 457/727 and 331/562. These controls exercise network output
order, pixel sampling, lifting and reciprocal matching. The scale issue
appears on the larger change of focal length between phone and wall camera.

For other fixed cameras the worker would need device-specific overlay
handling, field of view and crop information, a supported distortion
model and tests covering optical zoom, night optics and stationary-view
detection. Wide and narrow inputs can need different feature scales.
Any model still needs calibrated metric references, overlap at several
depths and independent confirmation. This experiment does not change
which cameras get Tapo handling.
