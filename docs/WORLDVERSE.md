# Draw this view with WorldVerse

## One camera, one picture

`draw.worldverse.WorldVerse` consumes the [saved bundle](DRAW_VIEW.md). Pass one to
four photos and a textured mesh. Four is a working memory budget for this deployment.
The worker can select context from any number of sensors. More than four photos fail
unbilled, as does a missing mesh. A single target guide cannot supply the path.

Only numbered RGB PNGs, `meta.json`, `cameras.npz`, `rendering.npy` and `mask.npy`
travel to the GPU. The prompt is empty. The package uses metres (the loader's fixed
camera divisor is 5), OpenCV c2w and pixel centres at half integers. The bundle supplies
square-pixel 1280×720 references ready for the loader. Pass each pinhole unchanged.
Never apply recorded gains or depth scales again. There is no pixel comparison or
content selection. The loader has a tighter rotation check (1e-6) than the bundle.
Reject out-of-tolerance float32 cameras locally without moving them.

Choose the lowest sum of centre distance in metres and shortest 3D rotation in radians
(one metre per radian, ties in bundle order). That photo supplies the clean anchor.
Copy its camera to target 0. Linearly interpolate position and intrinsics and SLERP
rotation, copying the exact requested camera at the end. `PATH_FRAMES = 4` buys two
interior samples in one short AR chunk. The upstream `camera_chunks` accepts partial
chunks and `ar_first_chunk_size=F` implements its joint mode. `check_resize_height_width`
passes F through. Wan `encode_framewise` and `decode_framewise` process single frames,
so there is no 4k+1 constraint. Render every camera with `bundle.render`, including
the anchor. Store float32 RGB / 255, planar Z and coverage, plus separate all-zero
uint8 keep masks. The model normalizes guide depth internally. Export only the last PNG.

## Source and checkpoint review

Offline review of `9cad57fe7b50224dd3bb84f38dc39879d438449b` covered the upstream
README, NOTICE, LICENSE, pyproject, presets, input and acceleration docs, `infer.py`
and the inference path. The image copies the Python package and notices from the
local checkout. A SHA-256 over relative paths and file digests pins that code before
import. The image uses [exact runtime pins](../infra/modal/worldverse-requirements.txt)
with dependency resolution disabled. Torch and CUDA pins follow the Matrix Game lock.
No upstream installer, launch scripts, distributed runner, ffmpeg, geometry loader,
custom attention extension or model-supplied Python runs.

- WorldVerse code is Apache-2.0. NOTICE credits Apache-2.0 DiffSynth and Wan2.1 code.
  The checkpoint distribution includes a Wan2.1 VAE, UMT5 text encoder and tokenizer,
  and OpenCLIP ViT-H/14 vision encoder. The checkout contains no weight licence cards.
  Confirm terms for both releases and those bundled weights before use or redistribution.
  The Apache code notice alone cannot establish the grants for these files.
- The optional SageAttention code pin is `d9704247a5139ab4c03bf7fc6b35cc0e2cbb5ea4`
  (SM90 fix) and LightVAE code pin is `4359cdfac1a27c22e21f57bb92802b18f8d98f70`.
  Their licence texts and the `lightx2v/LightVAE` Lite decoder card, revision and digest
  are absent offline. Both packages are excluded. Use Torch SDPA and the original
  bundled decoder. `LIGHTVAE_REVISION` is deliberately empty and enabling Lite fails.
  Do not fetch `lightvae-lite-wan21-decoder.safetensors` from a floating branch.
- The CPU fill downloads only release data at the selected Hub revision, checks
  size and LFS SHA-256 or Git blob ID against the pinned manifest, then calls
  `inspect_checkpoint` to check mode, paths, denoiser keys, FP32 shapes and byte count.
  AR is `Yuppie1204/WorldVerse-AR@706672f6e8392e015944ab6d7c3cac0cd4b240dc`.
  Standard is `Yuppie1204/WorldVerse@002f4b009ca345f7cd5fa907469f493af38ef7ec`.
  The Hub is trusted for pinned metadata. The Volume is trusted after fill.
- Inference has a read-only Volume, disabled network and no secrets. The upstream
  loader reads local JSON and safetensors. Non-safetensors components can invoke
  `torch.load(weights_only=True)` (restricted unpickling). AutoTokenizer reads the
  local directory without enabling remote code. The separate Gaussian loader has a
  plain `torch.load` compatibility path. The request allowlist excludes geometry.
  NumPy reads disable pickle. Each call uses a temporary directory on the container.
  The function returns PNG bytes, synchronized elapsed seconds and a version identifying
  the release, source and implementation. No web endpoint is registered.

## Planning cost for one 1280×720 picture

**Source facts.** The README names a Wan2.1-I2V-14B backbone. The acceleration guide
gives 80 × 45 = 3,600 spatial tokens per frame. With four photos, the loader removes
the anchor from reference attention, leaving 10,800 reference tokens and 14,400
target tokens (25,200 total). The standard preset does 35 steps, CFG 5, two
sequential passes per step even with an empty negative prompt. AR uses shift 5,
four steps, CFG 1 and one reference prefill. The README favours standard for unseen
surfaces and AR for a well-covered path. Set `MODE` in the Modal app to choose.
AR is the default for cost. No local GPU measurements or published single-GPU
timings for this request were available.

**Estimates, decimal GB.** Assume 40 layers at width 5,120 and BF16. Allow 28 GB
for 14B backbone parameters, 12 GB for encoders and VAE, 8 GB for control and
other weights, and 20 GB for activations and workspace. One cached camera projection
per layer adds 40 × 5,120 × 2 bytes per query token. Standard totals about
68 + 10.3 = 78 GB. AR adds 5.9 GB of target projections and the joint KV buffer
(2 × 40 × 25,200 × 5,120 × 2 = 20.6 GB), about 95 GB total. Transient allocations
can add more. Choose one H200 for resident headroom over 80 GB cards and a 96 GB
RTX PRO 6000. At the supplied GPU prices H200 costs 16% more per second than H100
and B200 costs 50% more than H200. No B200 speedup has been demonstrated here.

Approximate backbone work for Q queries and K keys as
`W(Q,K) = 2 × 14e9 × Q + 4 × 40 × 5120 × Q × K` FLOPs. Assume effective 300 TFLOP/s
including control overhead, plus 20 s for conditioning, VAE and I/O. These assumptions
are for sizing only. Standard could use just the discrete anchor and destination,
dropping 7,200 tokens, two guide renders and two decodes. That reduces quadratic
attention work by 1 − (18/25.2)² ≈ 49% and estimated backbone work by 37%.

| Mode     | Backbone work per picture                   | Warm method    | Cold method    | Isolated total |
| -------- | ------------------------------------------- | -------------- | -------------- | -------------- |
| AR       | W(10800,10800) + 4 W(14400,25200) ≈ 3.20 PF | 31 s / $0.049  | 121 s / $0.191 | 136 s / $0.215 |
| Standard | 70 W(25200,25200) ≈ 85.8 PF                 | 306 s / $0.484 | 396 s / $0.626 | 411 s / $0.650 |

Rate = 0.001386 + 4 × 0.0000131 + 64 × 0.00000222 = **$0.00158048/s**.
Assume 90 s cold model load (~80 GB at 1 GB/s plus 10 s setup), 5 s container
startup and 10 s billed idle. The adapter reserves (420 + 5 + 10) × rate =
**$0.6875088** per picture, so the API requires a cap of at least 69 cents.
The recorded cost uses (measured method seconds + 15) × rate, including the first
weight load in the measured time. The isolated column includes both overheads.
The 15 s allowance is an estimate even when requests share a warm container.
Queue and upload time can consume the worker deadline.
The 420 s timeout may cut off a slow cold call, especially standard. Never retry
an ambiguous call. Storage, network and image builds have no supplied rates.

## First test picture

Run from the repo root with the reviewed checkout in `~/.cache/draw-view/worldverse`,
a configured operator Modal client and a private saved bundle in `$TMPDIR/bundle`.
These commands incur charges. The test name selects a separate app and Volume.

```bash
cd tools/live
export WORLDVERSE_APP=worldops-draw-worldverse-test-first
uv run --group vision modal run ../../infra/modal/worldverse.py::fill
uv run --group vision modal deploy ../../infra/modal/worldverse.py
uv run --group vision python -m draw.worldverse "$TMPDIR/bundle" "$TMPDIR/picture.png"
```

Allow 900 s + 10 s idle for fill. At 4 cores and 16 GiB this is
910 × (4 × 0.0000131 + 16 × 0.00000222) ≈ $0.080 ($0.317 at the 3,600 s timeout
plus idle). Deploy has $0 estimated inference compute at zero minimum containers.
One isolated cold AR picture is about $0.215. Verify actual timings, peak memory,
alignment, fidelity and the provider bill on that first run.
