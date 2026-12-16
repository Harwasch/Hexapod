"""One small, synthetic end-to-end scan. No R2, user captures or production deployment."""

import json
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

import modal

HERE = Path(__file__).resolve().parent
app = modal.App("hex-scan-smoke")
if modal.is_local():
    sys.path.insert(0, str(HERE))
    from mesh_image import base

    root = HERE.parents[1]
    pipeline = root / "tools/pipeline"
    ignore = [
        ".venv",
        "tests",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    ]
    image = (
        base.pip_install(
            "pycolmap==4.2.0",
            "numpy==2.5.3",
            "pillow==13.0.0",
            "pyyaml==6.0.3",
            "imageio-ffmpeg==0.6.0",
            "opencv-python-headless==4.10.0.84",
        )
        .env(
            {
                "QT_QPA_PLATFORM": "offscreen",
                "HF_HUB_DISABLE_XET": "1",
                "MKL_NUM_THREADS": "4",
            }
        )
        .add_local_dir(pipeline, "/opt/pipeline", ignore=ignore)
        .add_local_dir(root / "tools/captures", "/opt/captures", ignore=ignore)
        .add_local_dir(
            root / "tools/scan-to-scene", "/opt/scan-to-scene", ignore=ignore
        )
        .add_local_file(
            pipeline / "tests/tree_frames.py", "/opt/pipeline/tree_frames.py"
        )
        .add_local_file(
            root / "data/tiles/synthetic-tree/source/splat.ply", "/opt/fixture.ply"
        )
    )
else:
    image = None


def synthetic(path, upload):
    import capture_bundle
    import tree_frames

    truth = tree_frames.render_orbit(
        Path("/opt/fixture.ply"), path / "source", count=30
    )
    k = truth.intrinsics
    payload = path / "bundle"
    payload.mkdir()
    rows = []
    for i, pose in enumerate(truth.poses):
        name = f"still_{i:08d}.jpg"
        (path / "source" / pose.name).rename(payload / name)
        frame = {
            "index": i,
            "timestamp": i,
            "trackingState": "normal",
            "imageWidth": k.width,
            "imageHeight": k.height,
            "intrinsics": [k.fx, 0, k.cx, 0, k.fy, k.cy, 0, 0, 1],
            "transform": capture_bundle.camera_to_world(pose.rotation, pose.translation)
            .ravel()
            .tolist(),
            "exposureDurationS": 0.001,
        }
        rows.append({"file": name, "frame": frame, "blurPixels": 0})
    (payload / "stills.json").write_text(json.dumps(rows))
    (payload / "frames.jsonl").write_text(json.dumps(rows[0]["frame"]) + "\n")
    manifest = {
        "version": 2,
        "mode": "model",
        "format": "hex-capture",
        "device": "Simulated",
        "startedAt": "2026-01-01T00:00:00Z",
        "frameLog": "frames.jsonl",
        "stillLog": "stills.json",
        "frameCount": 1,
        "depthFrameCount": 0,
        "smoothedDepthFrameCount": 0,
        "files": [
            {"path": p.name, "bytes": p.stat().st_size} for p in payload.iterdir()
        ],
    }
    (payload / "manifest.json").write_text(json.dumps(manifest))
    upload.mkdir()
    with tarfile.open(
        upload / "capture.hexcap", "w", format=tarfile.USTAR_FORMAT
    ) as tar:
        for p in payload.iterdir():
            tar.add(p, arcname=p.name)


# One L4, at most 4 CPU cores and 24 GiB for 40 min (twice a 20 min forecast).
# At list rates the compute ceiling is below $0.80. No retries on failure.
@app.function(
    image=image,
    gpu="L4",
    cpu=(2, 4),
    memory=(16384, 24576),
    timeout=2400,
    retries=0,
    max_containers=1,
    single_use_containers=True,
)
def smoke():
    import subprocess

    sys.path.insert(0, "/opt/pipeline")
    from executor import execute
    from recipe import load_recipe
    from runners import LocalRunner, RunnerSet
    from workdir import Workdir

    with TemporaryDirectory() as folder:
        path = Path(folder)
        work = Workdir.create(path / "work")
        synthetic(path, work.input_path("upload"))
        try:
            execute(
                load_recipe("model-reconstruct"), work, RunnerSet.cloud(LocalRunner())
            )
        finally:
            for log in sorted(work.root.rglob("log.txt")):
                print(log, log.read_text()[-2000:])
        out = work.out_dir("mesh")
        assert (out / "model.glb").read_bytes().startswith(b"glTF")
        assert (out / "scene/scene.blend").stat().st_size
        for level in range(3):
            glb = out / f"scene/lod{level}.glb"
            data = glb.read_bytes()
            assert b"meshopt_compression" in data and b"KHR_texture_basisu" in data
        print(
            "Refinement",
            json.loads((work.out_dir("pose") / "poses/poses.json").read_text())[
                "refinement"
            ]["status"],
        )
        print("Synthetic scores", (out / "scene/scores/iterations.jsonl").read_text())
        trial = path / "trial"
        subprocess.run(
            [
                sys.executable,
                "/opt/scan-to-scene/refine.py",
                str(out / "model.glb"),
                str(work.out_dir("normalize") / "holdout"),
                str(trial),
                "--iterations",
                "2",
            ],
            check=True,
        )
        assert (
            trial / (trial / "best.txt").read_text().strip() / "scene.glb"
        ).is_file()
        print("Agent scores", (trial / "iterations.jsonl").read_text())
