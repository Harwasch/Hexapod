"""Time the steps before the mesh on ONE real scan: fetching, cutting photos, solving cameras.

    modal run infra/modal/prep_bench.py --upload captures/<...>/ \
        [--segments captures/bundles/<bundle>/live/] --cores 4,8,16

Reads R2 inside Modal and publishes nothing. Only times and scores come back: no picture,
camera position or model of the scan leaves the container. Each number of cores gets a
container of its own that runs this checkout's own stages, with that many threads.
"""

import json
import sys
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


def _prepare(upload, segments, cores):
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import os
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    import boto3

    import arkit_ingest

    root = Path("/tmp/prep")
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
        lambda: arkit_ingest.normalize(Context("normalize", {**PHOTOS, "threads": cores})),
    )
    solved = timed(
        "pose", lambda: arkit_ingest.pose(Context("pose", {"colmap": "4.2", "threads": cores}))
    )
    refinement = json.loads(solved.metrics["refinement"])
    return {
        "cores": cores,
        "steps": steps,
        "photos": cut.metrics["frames"],
        "registered": solved.metrics["registered"],
        "points3D": solved.metrics["points3D"],
        "refined": refinement.get("status"),
        "reprojectionPx": refinement.get("reprojectionAfterPx"),
    }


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


@app.local_entrypoint()
def main(upload, segments="", cores="4,8,16"):
    calls = [RUNS[int(n)].spawn(upload, segments, int(n)) for n in cores.split(",")]
    for call in calls:
        try:
            print(json.dumps(call.get(), indent=1))
        except Exception as error:
            print(repr(error))
