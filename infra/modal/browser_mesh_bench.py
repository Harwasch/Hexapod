"""Build one browser-style recording with the real toolchain and score it. No R2, no deploy.

An ephemeral app: `modal run` starts it and it is gone when the run ends.

    modal run infra/modal/browser_mesh_bench.py --recording rec.mp4 --track track.json \
        --truth truth.json --start-ms 0 --out DIR [--mesh]

`track.json` is what `python -m vision.bench FRAMES --track` wrote: the camera's own live
track, `[{ms, c2w}]`. `truth.json` is `{ms: c2w}` from a phone that measured its pose. Both
use the clock on which the recording starts at `--start-ms`.

Without `--mesh` only the CPU stages run (a few cents). With it the saved poses go on to the
recipe's own mesh stage on one L4.
"""

import io
import json
import sys
import tarfile
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import modal

HERE = Path(__file__).resolve().parent
app = modal.App("worldops-browser-mesh-bench")
RECIPE = "browser-mesh"
if modal.is_local():
    sys.path.insert(0, str(HERE))
    import app as production

    cpu_image, mesh_image = production.cpu_image, production.mesh_image
    PIPELINE = production.PIPELINE_DIR
else:
    cpu_image = mesh_image = None
    PIPELINE = "/opt/pipeline"


def packed(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        tar.add(folder, arcname=".")
    return buffer.getvalue()


def unpack(data: bytes, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter="data")


def run(work, ids, inputs, params=None) -> tuple[float, str]:
    """Some of the shipped recipe's own stages, unchanged, with their logs printed."""
    from dataclasses import replace

    import stages  # noqa: F401
    from executor import execute
    from recipe import load_recipe
    from runners import LocalRunner, RunnerSet

    whole = load_recipe(RECIPE).with_params(params or {})
    part = replace(
        whole,
        stages=tuple(s for s in whole.stages if s.id in ids),
        inputs=tuple(inputs),
    )
    began, error = time.monotonic(), ""
    try:
        execute(part, work, RunnerSet.cloud(LocalRunner()))
    except Exception as failure:
        error = f"{type(failure).__name__}: {failure}"
    for log in sorted(work.root.rglob("log.txt")):
        print("==", log.relative_to(work.root))
        print(log.read_text()[-3000:])
    return round(time.monotonic() - began, 1), error


def score(work, truth: list) -> dict:
    """Solved cameras against measured ones: how much too big, and how far off in metres.

    `sized` turns and shifts the walk onto the truth and keeps its size, which is what a
    person sees in the place. `shape` also fits the size: what COLMAP alone got wrong.
    """
    import browser_track
    import numpy as np
    import sfm

    model = sfm.read_model(work.out_dir("pose") / "poses")
    meta = json.loads((work.out_dir("normalize") / "frames_meta.json").read_text())
    times = {f["name"]: float(f["offsetS"]) for f in meta["frames"]}
    rows = browser_track.rows_of(truth)
    stamps = [r.t for r in rows]
    pairs = [
        (image.centre, live.centre)
        for image in model.images
        if (live := browser_track.at(rows, stamps, times[image.name])) is not None
    ]
    ours, real = (np.array(side) for side in zip(*pairs, strict=True))
    a, b = ours - ours.mean(axis=0), real - real.mean(axis=0)
    u, s, vt = np.linalg.svd(b.T @ a)
    d = np.array([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    turn = u @ np.diag(d) @ vt
    fitted = float((s * d).sum() / (a**2).sum())

    def off(scale: float) -> dict:
        left = np.linalg.norm(scale * a @ turn.T - b, axis=1)
        return {
            "median_cm": round(100 * float(np.median(left)), 2),
            "p95_cm": round(100 * float(np.percentile(left, 95)), 2),
        }

    return {
        "frames": len(meta["frames"]),
        "solved": len(model.images),
        "scored": len(pairs),
        "too_big_percent": round(100 * (1 / fitted - 1), 2),
        "sized": off(1.0),
        "shape": off(fitted),
    }


@app.function(image=cpu_image, cpu=(4, 4), memory=8192, timeout=3600, retries=0, max_containers=1)
def cameras(name: str, recording: bytes, track: list, truth: list) -> dict:
    sys.path.insert(0, PIPELINE)
    from workdir import Workdir

    with TemporaryDirectory() as folder:
        work = Workdir.create(Path(folder) / "work")
        upload = work.input_path("upload")
        upload.mkdir()
        (upload / name).write_bytes(recording)
        seconds, error = run(work, ("normalize", "pose"), ("upload",), {"pose": {"track": track}})
        out: dict = {"seconds": seconds, "error": error}
        if not error:
            step = json.loads(work.step_path("pose").read_text())
            out |= {"step": step, "score": score(work, truth)}
            out["meta"] = work.artifact_path("normalize", "frames_meta.json").read_text()
            for stage, artifact in (("normalize", "frames"), ("pose", "poses")):
                out[artifact] = packed(work.artifact_path(stage, artifact))
        return out


# At most $1.1 an hour with its CPU and memory; the timeout caps one build near $1.65.
@app.function(
    image=mesh_image,
    gpu="L4",
    cpu=(2, 4),
    memory=(16384, 24576),
    timeout=5400,
    retries=0,
    max_containers=1,
    single_use_containers=True,
)
def surface(frames: bytes, poses: bytes) -> dict:
    sys.path.insert(0, PIPELINE)
    from workdir import Workdir

    with TemporaryDirectory() as folder:
        work = Workdir.create(Path(folder) / "work")
        unpack(frames, work.input_path("frames"))
        unpack(poses, work.input_path("poses"))
        seconds, error = run(work, ("mesh",), ("frames", "poses"))
        out: dict = {"seconds": seconds, "error": error}
        if not error:
            out["real"] = packed(work.artifact_path("mesh", "real"))
        return out


def timed(rows: str, start_ms: float) -> list:
    """`[{ms, c2w}]` or `{ms: c2w}` as seconds into the recording."""
    values = json.loads(Path(rows).read_text())
    if isinstance(values, dict):
        values = [{"ms": float(ms), "c2w": c2w} for ms, c2w in values.items()]
    return [{"t": (row["ms"] - start_ms) / 1000, "c2w": row["c2w"]} for row in values]


@app.local_entrypoint()
def main(
    recording: str, track: str, truth: str, out: str, start_ms: float = 0.0, mesh: bool = False
) -> None:
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    source = Path(recording)
    solved = cameras.remote(
        f"recording{source.suffix}",
        source.read_bytes(),
        timed(track, start_ms),
        timed(truth, start_ms),
    )
    frames, poses = solved.pop("frames", None), solved.pop("poses", None)
    if meta := solved.pop("meta", None):
        (folder / "frames_meta.json").write_text(meta)
    print(json.dumps(solved, indent=1))
    (folder / "cameras.json").write_text(json.dumps(solved, indent=1))
    if frames is None or poses is None:
        return
    unpack(poses, folder / "poses")
    if not mesh:
        return
    built = surface.remote(frames, poses)
    if real := built.pop("real", None):
        unpack(real, folder / "real")
    print(json.dumps(built, indent=1))
    (folder / "mesh.json").write_text(json.dumps(built, indent=1))
