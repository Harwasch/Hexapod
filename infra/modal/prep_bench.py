"""Time the steps before the mesh on ONE real scan: fetching, cutting photos, solving cameras.

    modal run infra/modal/prep_bench.py --upload captures/<...>/ \
        [--segments captures/bundles/<bundle>/live/] \\
        --runs 4:4:sequential,4:8:tracked,8:8:tracked,16:16:every

A run is cores:threads:pairs, in a container of its own with this checkout's own stages.
`pairs` is which photos are matched: `sequential` as before, `tracked` chosen from the
phone's cameras, `every` two of them. The last is the reference: every other run's cameras
are compared with the last run's.

Reads R2 inside Modal and publishes nothing. Only times and scores come back: no picture,
camera position or model of the scan leaves Modal.
"""

import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
app = modal.App("hex-prep-bench")
if modal.is_local():
    sys.path.insert(0, str(HERE))
    from app import cpu_image

    IGNORE = [".venv", "tests", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"]
    ROOT = HERE.parents[1]
    image = cpu_image.add_local_dir(
        ROOT / "tools/pipeline", "/opt/pipeline", ignore=IGNORE
    ).add_local_dir(ROOT / "tools/captures", "/opt/captures", ignore=IGNORE)
else:
    image = None

#: recipes/photo-mesh.yaml's choice of photos.
PHOTOS = {"max_frames": 350, "min_move_m": 0.05, "min_turn_deg": 5.0}


def _prepare(upload, segments, cores, threads, pairs):
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import importlib
    import os
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    import boto3

    import arkit_ingest
    import tracked_pairs

    # Undoes the last run's `every` in a warm container.
    importlib.reload(tracked_pairs)
    if pairs == "every":

        def every(frames):
            return [(i, j) for i in range(len(frames)) for j in range(i + 1, len(frames))]

        tracked_pairs.tracked_pairs = every
    # Its own for each run: a warm container keeps its disk.
    held = tempfile.TemporaryDirectory(prefix="prep-")
    root = Path(held.name)
    steps = []

    class Context:
        recipe = "photo-mesh"

        def __init__(self, stage, params):
            self.params, self.stage = params, root / stage
            self.work_dir = self.stage / "work"
            self.work_dir.mkdir(parents=True)

        def param(self, key, default=None):
            return self.params.get(key, default)

        def input(self, key):
            return root / "upload" if key == "upload" else root / "normalize/out" / key

        def output(self, key):
            path = self.stage / "out" / key
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.suffix:
                path.mkdir(exist_ok=True)
            return path

        def log(self, line):
            pass

        def run(self, argv):
            began = time.monotonic()
            done = subprocess.run(list(argv), cwd=self.work_dir, capture_output=True, text=True)
            name = " ".join(Path(part).name for part in argv[:2])
            steps.append([name, round(time.monotonic() - began, 1)])
            if done.returncode:
                raise RuntimeError(f"{name} exited {done.returncode}")

    def timed(what, action):
        began = time.monotonic()
        result = action()
        steps.append([f"= {what}", round(time.monotonic() - began, 1)])
        return result

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "auto"),
    )
    bucket = os.environ["OBJECT_STORAGE_BUCKET"]

    def fetch():
        wanted = []
        for prefix, folder in ((upload, "upload"), (segments, "upload/live")):
            if not prefix:
                continue
            (root / folder).mkdir(parents=True, exist_ok=True)
            pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
            for page in pages:
                for entry in page.get("Contents", []):
                    target = root / folder / Path(entry["Key"]).name
                    wanted.append((entry["Key"], str(target)))
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda pair: client.download_file(bucket, *pair), wanted))

    timed("fetch", fetch)
    cut = timed(
        "normalize",
        lambda: arkit_ingest.normalize(Context("normalize", {**PHOTOS, "threads": threads})),
    )
    settings = {"threads": threads, "pairs": "sequential" if pairs == "sequential" else "tracked"}
    solved = timed("pose", lambda: arkit_ingest.pose(Context("pose", settings)))
    refinement = json.loads(solved.metrics["refinement"])
    with sqlite3.connect(root / "pose/work/arkit.db") as db:
        counted = "SELECT count(*), sum(rows >= 15), sum(rows) FROM two_view_geometries"
        tried, held, matches = db.execute(counted).fetchone()
    poses = json.loads((root / "pose/out/poses/poses.json").read_text())
    held.cleanup()
    return {
        "run": f"{cores}:{threads}:{pairs}",
        "steps": steps,
        "photos": cut.metrics["frames"],
        "pairs": {"tried": tried, "held": held, "matches": matches},
        "registered": solved.metrics["registered"],
        "points3D": solved.metrics["points3D"],
        "refined": refinement.get("status"),
        "why": refinement.get("fallbackReason"),
        "reprojectionPx": refinement.get("reprojectionAfterPx"),
        "observations": refinement.get("observationsAfter"),
    }, {i["name"]: (i["qvec"], i["tvec"]) for i in poses["images"]}


SETTINGS = {
    "image": image,
    "secrets": [modal.Secret.from_name("twin-object-storage")],
    "timeout": 3600,
    "retries": 0,
}
RUNS = {
    cores: app.function(
        cpu=cores, memory=16384, name=f"prepare_{cores}", serialized=False, **SETTINGS
    )(_prepare)
    for cores in (4, 8, 16)
}


def _apart(poses, reference):
    """How far the cameras of two solves are apart once laid over each other."""
    import numpy as np

    import sfm

    names = sorted(set(poses) & set(reference))
    turns, centres = [], []
    for solve in (poses, reference):
        turn = np.stack([sfm.quat_to_matrix(solve[n][0]) for n in names])
        turns.append(turn)
        centres.append(np.stack([-r.T @ solve[n][1] for r, n in zip(turn, names, strict=True)]))
    # The rigid move that lays one path on the other (Kabsch), without a change of size.
    middle = [c.mean(axis=0) for c in centres]
    u, _, vt = np.linalg.svd((centres[0] - middle[0]).T @ (centres[1] - middle[1]))
    move = (u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt).T
    gap = np.linalg.norm((centres[0] - middle[0]) @ move.T + middle[1] - centres[1], axis=1)
    size = [np.linalg.norm(c - m, axis=1).mean() for c, m in zip(centres, middle, strict=True)]
    angle = [sfm.rotation_angle_deg(a @ move.T, b) for a, b in zip(turns[0], turns[1], strict=True)]
    return {
        "photos": len(names),
        "gapCm": {q: round(float(np.percentile(gap, q)) * 100, 2) for q in (50, 95, 100)},
        "angleDeg": {q: round(float(np.percentile(angle, q)), 3) for q in (50, 95, 100)},
        "size": round(float(size[0] / size[1]), 5),
    }


@app.function(image=image, timeout=7200, retries=0)
def compare(upload, segments, runs):
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    calls = []
    for run in runs:
        cores, threads, pairs = run.split(":")
        calls.append(RUNS[int(cores)].spawn(upload, segments, int(cores), int(threads), pairs))
    results, failed = [], []
    for run, call in zip(runs, calls, strict=True):
        try:
            results.append(call.get())
        except Exception as error:
            failed.append({"run": run, "error": repr(error)[:500]})
    if results and results[-1][0]["run"] == runs[-1]:
        for report, poses in results[:-1]:
            report["fromReference"] = _apart(poses, results[-1][1])
    return [report for report, _ in results] + failed


@app.local_entrypoint()
def main(upload, segments="", runs="4:4:sequential,4:8:tracked,8:8:tracked,16:16:every"):
    print(json.dumps(compare.remote(upload, segments, runs.split(",")), indent=1))
