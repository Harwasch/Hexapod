# Draw this view with WorldVerse

## One camera, one picture

`draw.worldverse.WorldVerse` takes 1–16 photos from the [saved bundle](DRAW_VIEW.md).
Target 0 uses the nearest live camera, or the nearest scan camera if there
are no live photos. Minimize centre distance in metres plus rotation in radians,
breaking ties in bundle order. Interpolate position and intrinsics linearly
and rotation by SLERP. Four frames make one partial AR chunk. Return only
the last PNG at the exact requested camera.

With live photos, project only their RGB and planar depth into all four cameras.
The nearest surface wins. Unseen pixels have zero RGB, depth and opacity.
Never fill from the scan. Scan-only bundles still render the textured mesh
at each camera and fail unbilled without it.

Only numbered RGB PNGs, `meta.json`, `cameras.npz`, `rendering.npy` and `mask.npy`
travel to the GPU. Use an empty prompt, metres, OpenCV c2w, half-integer pixel
centres and square-pixel 1280×720 references. Reject float32 rotations outside
the loader’s 1e-6 tolerance. Store float32 RGB / 255, Z and opacity plus a
separate all-zero uint8 keep mask. Never reapply gains or depth scales.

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
- Inference has **outbound network access**. Modal downloads inputs over 2 MiB
  from its blob store with the container's own login (observed packages were
  5–97 MB). Both `block_network` and `restrict_modal_access` make every real call
  fail. The container has no configured secrets, read-only weights and offline Hub
  loading. Nothing technical stops code in it from sending photos out or using
  the Modal workspace. The protection is the pinned, reviewed source.
  The upstream loader reads local JSON and safetensors. Non-safetensors components can invoke
  `torch.load(weights_only=True)` (restricted unpickling). AutoTokenizer reads the
  local directory without enabling remote code. The separate Gaussian loader has a
  plain `torch.load` compatibility path. The request allowlist excludes geometry.
  NumPy reads disable pickle. Each call uses a temporary directory on the container.
  The function returns PNG bytes, synchronized elapsed seconds and a version identifying
  the release, source and implementation. No web endpoint is registered.

## Measured pictures

One simulated room, mostly single runs. On H200, AR took about 14 s warm
($0.02 of GPU time) and 60–120 s cold ($0.10–0.19). One 16-photo cold run
took 118 s. The live guide aligned within one pixel in three cases.
Without a guide the view drifted up to 69 pixels. The scan guide could
restore the old chair or merge it with the moved one.

The adapter reserves 435 s at $0.00158048/s (69-cent cap minimum).
It records method seconds including weight load plus an estimated 15 s
for startup and idle. Queue and upload time also use the job deadline.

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
