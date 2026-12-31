"""How far two finished scans of one place sit apart (tools/pipeline/scan_gap.py). CPU only.

    modal run infra/modal/two_scans.py --newer <job> --older <job> \
        [--newer-pose "x y z qx qy qz qw"] [--older-pose ...] [--stage mesh|quick]

Reads both builds' models, cameras and photos from private storage inside Modal, writes
nothing there, and prints numbers only: no picture, no key and no id. The poses are the
scans' own in the place (default: none). About 10 minutes on 8 cores, under $0.20; the
timeout caps it at an hour.
"""

import json
import sys
from pathlib import Path

import modal

app = modal.App("hex-scan-gap")
if modal.is_local():
    ROOT = Path(__file__).resolve().parents[2]
    image = (
        modal.Image.debian_slim("3.12")
        .apt_install("libgl1", "libgomp1", "libglib2.0-0", "libx11-6")
        .pip_install(
            "numpy",
            "scipy",
            "open3d==0.19.0",
            "opencv-python-headless",
            "boto3==1.43.94",
        )
        .env({"PYTHONUNBUFFERED": "1"})
        .add_local_file(
            ROOT / "tools/pipeline/scan_gap.py", "/opt/pipeline/scan_gap.py"
        )
    )
else:
    image = None

WIDE = 960
KINDS = {
    5120: "i1",
    5121: "u1",
    5122: "<i2",
    5123: "<u2",
    5125: "<u4",
    5126: "<f4",
}
#: Photos of the newer scan that look for partners among all of the older one's.
NEWER, OLDER = 140, 350


def placed(text):
    import numpy as np
    from scipy.spatial.transform import Rotation

    out = np.eye(4)
    if text:
        values = [float(v) for v in text.split()]
        out[:3, 3] = values[:3]
        out[:3, :3] = Rotation.from_quat(values[3:]).as_matrix()
    return out


def positions(data):
    """Vertices and faces of a GLB as gltfpack writes it: whole numbers, sized by the node."""
    import struct

    import numpy as np

    size = struct.unpack_from("<I", data, 12)[0]
    document, blob = json.loads(data[20 : 20 + size]), data[28 + size :]

    def rows(index, width):
        a = document["accessors"][index]
        view = document["bufferViews"][a["bufferView"]]
        kind = np.dtype(KINDS[a["componentType"]])
        start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = view.get("byteStride") or kind.itemsize * width
        return np.ndarray(
            (a["count"], width), kind, blob, start, (stride, kind.itemsize)
        ).copy()

    vertices, faces, n = [], [], 0
    inner = {c for node in document["nodes"] for c in node.get("children", [])}
    for i, node in enumerate(document["nodes"]):
        if "mesh" not in node:
            continue
        if {"rotation", "matrix"} & node.keys() or i in inner:
            raise ValueError("expected a GLB with only sizes and shifts on its nodes")
        size, shift = node.get("scale", [1, 1, 1]), node.get("translation", [0, 0, 0])
        for part in document["meshes"][node["mesh"]]["primitives"]:
            v = rows(part["attributes"]["POSITION"], 3)
            whole = document["accessors"][part["attributes"]["POSITION"]].get(
                "normalized"
            )
            top = np.iinfo(v.dtype).max if whole else 1
            vertices.append(v / top * size + shift)
            faces.append(rows(part["indices"], 1).reshape(-1, 3).astype(np.int64) + n)
            n += len(v)
    return np.vstack(vertices), np.vstack(faces)


def load(job, pose, stage, most):
    import gzip
    import os
    from concurrent.futures import ThreadPoolExecutor

    import boto3
    import cv2
    import numpy as np
    import scan_gap
    from scipy.spatial.transform import Rotation

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "auto"),
    )
    bucket = os.environ["OBJECT_STORAGE_BUCKET"]
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=f"runs/{job}/"
    )
    keys = [o["Key"] for page in pages for o in page.get("Contents", [])]

    def read(key):
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()

    def one(name, *parts):
        found = [
            k
            for k in keys
            if k.endswith("/" + name) and all(f"/{p}/" in k for p in parts)
        ]
        if not found:
            raise ValueError(f"this build has no {name} for {parts}")
        return max(found, key=len) if len(found) > 1 else found[0]

    meta = json.loads(read(one("frames_meta.json", "normalize")))
    track = json.loads(gzip.decompress(read(one("photo-poses.json.gz", stage))))
    vertices, faces = positions(read(one("lod1.glb", stage)))
    solved = {row["us"]: row for row in track["frames"] if row["status"] == "solved"}
    chosen = []
    for frame, record in zip(meta["frames"], meta["arkit"], strict=True):
        row = solved.get(round((track["origin"] + record["timestamp"]) * 1e6))
        if row is not None:
            chosen.append((frame["name"], record, row))
    chosen = [
        chosen[i] for i in np.unique(np.linspace(0, len(chosen) - 1, most).astype(int))
    ]
    axes = np.diag([1.0, -1.0, -1.0, 1.0])
    paths = {
        k.rsplit("/", 1)[1]: k for k in keys if "/normalize/" in k and "/frames/" in k
    }

    def photo(item):
        name, record, row = item
        grey = cv2.imdecode(
            np.frombuffer(read(paths[name]), np.uint8), cv2.IMREAD_GRAYSCALE
        )
        lens, p = row["lens"], row["lens"]["params"]
        f = [p.get("fx", p.get("f")), p.get("fy", p.get("f"))]
        k = np.array([[f[0], 0, p["cx"]], [0, f[1], p["cy"]], [0, 0, 1.0]])
        scale = WIDE / lens["width"]
        grey = cv2.resize(
            grey, (WIDE, round(lens["height"] * scale)), interpolation=cv2.INTER_AREA
        )
        k[:2] *= scale
        bend = np.array([p.get(n, 0.0) for n in ("k1", "k2", "p1", "p2")])
        if bend.any():
            grey = cv2.undistort(grey, k, bend)
        camera = np.eye(4)
        camera[:3, 3] = row["pose"][:3]
        camera[:3, :3] = Rotation.from_quat(row["pose"][3:]).as_matrix()
        phone = np.array(
            record.get("phoneTransform", record["transform"]), float
        ).reshape(4, 4)
        return scan_gap.Photo(
            grey,
            k,
            pose @ camera @ axes,
            pose @ phone @ axes,
            float(record["timestamp"]),
        )

    with ThreadPoolExecutor(16) as pool:
        photos = list(pool.map(photo, chosen))
    return photos, scan_gap.Model(scan_gap.move(pose, vertices), faces), len(solved)


@app.function(
    image=image,
    cpu=8,
    memory=16384,
    timeout=3600,
    max_containers=1,
    retries=0,
    secrets=[modal.Secret.from_name("twin-object-storage")],
)
def measure(newer, older, newer_pose, older_pose, stage):
    sys.path.insert(0, "/opt/pipeline")
    import scan_gap

    mine, m, _ = load(newer, placed(newer_pose), stage, NEWER)
    theirs, t, _ = load(older, placed(older_pose), stage, OLDER)
    return scan_gap.report(mine, theirs, m, t)


@app.local_entrypoint()
def main(
    newer: str,
    older: str,
    newer_pose: str = "",
    older_pose: str = "",
    stage: str = "mesh",
):
    print(
        json.dumps(
            measure.remote(newer, older, newer_pose, older_pose, stage), indent=1
        )
    )
