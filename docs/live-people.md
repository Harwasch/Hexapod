# People and pets from a placed camera

The change worker has an opt-in CPU path for a registered Tapo bridge sensor or
a registered browser sending `fixed: true`. Set `LIVE_PEOPLE=1` on scene services
to enable it. The default is off. It needs the scan floor that the change worker
already loads. A stopped phone scan supplies fitted surfaces, sometimes an
inferred floor at the lowest mesh point. Unregistered, lost, drifting, moving
and simulated sources are excluded from this detector. The existing simulated
replay and non-bridge hub path are independent.

## Deployment

For a deployment that starts without a model download, pass
`--build-arg BAKE_LIVE_PEOPLE=1` when building the scene-services image.
From the repository root the equivalent local build is

```sh
docker build -f infra/scene.Dockerfile --build-arg BAKE_LIVE_PEOPLE=1 .
```

The builder needs HTTPS access to Hugging Face and its file CDN. The image
gains 108,074,865 bytes (about 103 MiB before compression) for Nano. The existing
`--group vision` already includes CPU ONNX Runtime and FlatBuffers. No extra
service, GPU or VM resize is needed.

Set `LIVE_PEOPLE=1` at runtime to enable detection. The build argument defaults
to `0` and never enables detection by itself. Without bundled weights, an enabled
worker needs outbound HTTPS on the first eligible video after a cache miss.
Unset `LIVE_PEOPLE` and restart to disable detection.

Build and runtime both use `~/.cache/worldops/models/nano.onnx` under the
image's non-root user. To change the directory, pass
`--build-arg LIVE_PEOPLE_MODELS=<directory>` and set the same
`LIVE_PEOPLE_MODELS` environment variable at runtime. Choose a directory the
runtime user can write. A volume mounted over the directory hides bundled weights.

The downloader reserves 2 GiB free and checks the byte count and SHA-256
before atomic rename. A mismatch fails the build. The worker verifies the file
again on reuse and backs off for a minute on failure. Replace a corrupt image
or remove the bad cache file before retrying.

All three FP32 exports are Apache-2.0 according to their respective ONNX
Community model cards. [Roboflow's model](https://huggingface.co/Roboflow/rf-detr-nano)
uses sparse COCO labels. The input is square RGB with ImageNet normalization.
These graphs go directly from pixels to patch convolution despite the processor
metadata disabling normalization. Only the following pinned files are accepted.

| Model card                                                         | Pinned file                                                                                                                      |     Bytes | SHA-256                                                            |
| ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------- | --------: | ------------------------------------------------------------------ |
| [Nano](https://huggingface.co/onnx-community/rfdetr_nano-ONNX)     | [384](https://huggingface.co/onnx-community/rfdetr_nano-ONNX/resolve/eae21cee0687a91bcf9fa071605c48d7705d2d91/onnx/model.onnx)   | 108074865 | `9cbac6b11ce34a03034e4d5a24cfac5f18632fd6761d1311dd640232088d7fee` |
| [Small](https://huggingface.co/onnx-community/rfdetr_small-ONNX)   | [512](https://huggingface.co/onnx-community/rfdetr_small-ONNX/resolve/63463b68b200177d1fea7015f11f3cebb0ba4eeb/onnx/model.onnx)  | 114680416 | `121cc1476a7b69d865ca4bdc2bca59a3239020d227e4c3f35a811bef81aeb7f1` |
| [Medium](https://huggingface.co/onnx-community/rfdetr_medium-ONNX) | [576](https://huggingface.co/onnx-community/rfdetr_medium-ONNX/resolve/8553cefdd984bbaeb9d9ca8743d6a6a1c3e29dce/onnx/model.onnx) | 121015411 | `768928acf337ac86d069c9d55a929e11e563c1e1d272a3ffc9366248d66b2654` |

## What the viewer receives

One model services the cameras of a scene in order of least recent service.
A new stream and a local change each wake the detector for one sample plus two
settling samples. The gate subtracts the global exposure shift on a 96 × 54
luma grid and checks for a cluster of residuals. The detector keeps a single
replaceable input per camera, the coarse change reference and numerical tracks.
It never records frames, extracts appearance descriptors or writes crops.
The separate pre-existing placement worker still does its own temporal denoising.

The bottom centre ray uses the stored pose, pixel-centre convention, scaled
intrinsics and radial coefficients. It intersects finite, possibly rotated support
planes. Upright people use the floor. A seated or clipped box can use the head
ray with a 1.25 or 1.72 m prior. Posture is heuristic. Floor error, hidden feet,
camera movement and a head at the horizon can all give wrong ranges.

Association is per camera, with class gating, velocity prediction and one-to-one
minimum-cost matching. There is no cross-camera identity or fusion, so overlapping
views can draw duplicates. The [v1.4 writer](live-protocol.md) persists anonymous
positions, sensor/time references and entered/lost events as scene history.
A quiet frame holds the previous figure without writes. Misses predict for up to
1.4 s and loss of video expires a track after 3 s. A calibration change or leave
retires tracks. The existing viewer shows a generic upright figure even when
the person is seated or lying.

## CPU measurements

From `tools/live` with the development environment installed, run the probe once
per variant, input height (360 or 720) and thread count. For example on Linux

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 MALLOC_ARENA_MAX=2 \
  heavy taskset -c 0-3 .venv/bin/python -m sim.people_bench nano 720 2
```

The scene-services VM is shared-cpu-4x with 4 GB. The comparison at four
threads also covers its vCPU count. Each run pins four cores, caps process
address spaces at 2,048 + 3 × 640 MiB, starts the buildup, refinement and
vision loops with local room/API stand-ins, and cycles three rendered views.
The fixed room has no concurrent scan or GPU job. After three warm-ups the
probe times 30 unthrottled passes including placement input, resize and decoding
of predictions. RSS is change process peak / sum of all four process peaks
in MiB. This excludes WebRTC transport, video decode, supervisor, real scan
work, network and Fly throttling.

| Variant | Threads | 640 × 360 fps | RSS       | 1280 × 720 fps | RSS       |
| ------- | ------: | ------------: | --------- | -------------: | --------- |
| Nano    |       4 |         12.05 | 396 / 659 |          12.00 | 403 / 666 |
| Small   |       4 |          6.66 | 487 / 749 |           6.42 | 493 / 755 |
| Medium  |       4 |          5.00 | 542 / 804 |           4.96 | 548 / 811 |
| Nano    |       2 |          6.87 | 389 / 652 |           6.72 | 393 / 656 |

Nano with two threads leaves two vCPUs free during inference. Each pass cost
283–290 ms of CPU. [Fly's shared baseline](https://fly.io/docs/machines/cpu-performance/)
is 5 ms per 80 ms per vCPU, or 0.25 core across the machine. Each scene starts
with five CPU seconds of detection credit, capped there and refilled at 0.08 CPU
second per second. CPU time spent in the change process during inference is
charged, including concurrent registration. Even two scenes leave a nominal
0.09 core baseline for other work. That headroom needs verification on Fly.

The per-camera limit is 2 Hz. In a separate 30 s scheduler run with three
continuously changing 720p inputs at 10 Hz, warm Nano and a moving rectangle,
inferences cycled every 0.5–0.6 s per camera for about 3.5 s. After that they
spaced out to about 3.7 s total per turn, or **11 s per camera**. One busy
camera can use every turn. Idle cameras stop consuming inference credit.
The slow sustained rate cannot maintain walking tracks in constant motion.
Network delays and simultaneous scans can lower either rate further.

## Held-out simulation

Run `uv run python -m sim.people` for the in-memory evaluation. The ordinary
test suite also exercises it when Nano is cached. A separate centred development
view was used to choose the 0.20 winning-class threshold. The two held-out
camera poses, focal length, clothes and paths differ. The first run exposed an
array equality exception on track expiry. After a regression test and an
identity comparison fix, the evaluation completed with the same model,
thresholds and placement settings.

Each trial starts warm with a fresh burst budget. Feed rendered RGB at 500 ms
steps through reception, gating, detection, tracking and serialization of the
v1.4 delta with local revision metadata. Score the visible state including
held and predicted figures. Match one-to-one by class and 3D distance within
75 cm. A wrong location counts as both a miss and a false positive. A changed
track ID for the same matched subject counts as a switch, including after a gap.
These are figure-level metrics, not COCO box precision.

| Scene          | Frames | Inferences |  TP |  FP |  FN | ID switches | Median / p95 cm on matches |
| -------------- | -----: | ---------: | --: | --: | --: | ----------: | -------------------------- |
| Standing       |     24 |         24 |  24 |   0 |   0 |           0 | 8.8 / 14.9                 |
| Seated         |     24 |         13 |  24 |   0 |   0 |           0 | 39.8 / 74.5                |
| Lying          |     24 |         13 |  12 |   0 |  12 |           0 | 18.1 / 19.8                |
| Cat            |     24 |         24 |  21 |   3 |   3 |           1 | 5.4 / 32.1                 |
| Dog            |     24 |         24 |  18 |   0 |   6 |           2 | 5.6 / 24.4                 |
| Two crossing   |     24 |         24 |  48 |   9 |   0 |           1 | 8.3 / 13.6                 |
| Empty night IR |    960 |          6 |   0 |   0 |   0 |           0 | —                          |
| Exposure steps |     96 |         24 |   0 |   0 |   0 |           0 | —                          |
| People on TV   |     24 |         24 |   0 |  20 |   0 |           0 | —                          |

Overall **82.1% precision, 87.5% recall**, 7.9 / 74.1 cm and four switches.
Median / p95 elapsed time from decoded frame through serialized update was
149 / 159 ms. CPU per sample was 1.29 / 2.03 ms asleep and 288 / 305 ms
awake. This excludes rendering, cold start, waiting for a turn, video transport
and the real API commit and broadcast.

The night inputs simulate eight hours sampled once per minute per camera
with monochrome gain and noise. Lighting takes four levels per view. Both
settled. A detected TV or laptop suppresses fully contained boxes, but a missed
screen can look like a real person. TV false positives, missed prone people,
extra crossing figures and seated range error are unresolved. Validate these
with consented, non-recorded cameras, along with real IR switching, stream
timestamps, calibration drift, compressed video and live resource contention.
