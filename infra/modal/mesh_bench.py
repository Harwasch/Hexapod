"""Time and score mesh builds of ONE real scan. Reads R2 inside Modal; publishes nothing.

    modal run infra/modal/mesh_bench.py --frames runs/<job>/.../normalize/frames/ \
        --poses runs/<job>/.../pose/poses/ --meta runs/<job>/.../normalize/frames_meta.json \
        --upload captures/<...>/ [--segments captures/bundles/<bundle>/live/] \
        [--variants old,new,nofill]

Leave --poses out to run this checkout's pose stage on the frames first, as the recipe does.

Every tenth frame is held out of the pose model the build sees, so it reaches neither
depth nor texture. Photo depth is estimated once and shared. Each variant runs the real
stage (`mesh_lods.build`), and what is scored is the published lod 1 GLB:

- picture: PSNR of the held-out photos over pixels every variant covers, and over all
  pixels (a hole is black), so a variant cannot win by leaving holes;
- shape: the held-out frames' own confident LiDAR against the surface's depth.

The scan lives only in an ephemeral volume that Modal deletes when the run ends. One L4
container with 8 cores and 32 GiB is about $1.45/h at list price; the timeout caps it.
"""

import json
import sys
import time
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
app = modal.App("hex-mesh-bench")
IGNORE = [
    ".venv",
    "tests",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
]
PINS = (
    "boto3==1.43.94",
    "pillow==13.0.0",
    "pyyaml==6.0.3",
    "imageio-ffmpeg==0.6.0",
    "opencv-python-headless==4.10.0.84",
)
if modal.is_local():
    sys.path.insert(0, str(HERE))
    from app import cpu_image as pose_image
    from mesh_image import base

    ROOT = HERE.parents[1]

    def _code(image: modal.Image) -> modal.Image:
        return (
            image.env({"PYTHONUNBUFFERED": "1", "QT_QPA_PLATFORM": "offscreen"})
            .add_local_dir(ROOT / "tools/pipeline", "/opt/pipeline", ignore=IGNORE)
            .add_local_dir(ROOT / "tools/captures", "/opt/captures", ignore=IGNORE)
        )

    build_image = _code(base.pip_install("numpy==2.5.3", *PINS))
    score_image = _code(
        modal.Image.debian_slim("3.12")
        .apt_install("libgl1", "libgomp1", "libglib2.0-0", "libx11-6")
        .pip_install("pycolmap==4.2.0", "scipy", "open3d==0.19.0", *PINS)
    )
else:
    build_image = score_image = pose_image = None

SECRET = modal.Secret.from_name("twin-object-storage")
DATA = Path("/data")
VARIANTS = {
    # Today's recipe, but with the bench container's cores.
    "old": {},
    "new": {"fill_lidar": True, "surface_triangles": 1_000_000, "refine": False},
    "nofill": {"surface_triangles": 1_000_000, "refine": False},
    "refined": {"fill_lidar": True, "surface_triangles": 1_000_000},
}
RECIPE = {
    "densify_resolution_level": 1,
    "refine_resolution_level": 1,
    "texture_resolution_level": 0,
    "max_texture_size": 4096,
    "coarse_resolution_level": 1,
    "fine_texture": 4096,
    "threads": 8,
}


def _parts(path):
    """(vertices, faces, uv, texture) of each primitive in an unquantized gltfpack GLB.

    gltfpack squeezes texture coordinates into KHR_texture_transform and keeps that even
    with -noq. trimesh ignores the extension, so its pictures are scrambled.
    """
    import io
    import struct

    import numpy as np
    from PIL import Image

    data = Path(path).read_bytes()
    size = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20 : 20 + size])
    blob = data[28 + size :]
    views = document["bufferViews"]

    def rows(index):
        accessor = document["accessors"][index]
        view = views[accessor["bufferView"]]
        kind = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[accessor["componentType"]]
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[accessor["type"]]
        packed = np.dtype(kind).itemsize * width
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        return np.ndarray(
            (accessor["count"], width),
            kind,
            blob,
            start,
            (view.get("byteStride") or packed, np.dtype(kind).itemsize),
        ).copy()

    def texture(material):
        entry = material["pbrMetallicRoughness"]["baseColorTexture"]
        image = document["images"][document["textures"][entry["index"]]["source"]]
        view = views[image["bufferView"]]
        start = view.get("byteOffset", 0)
        picture = Image.open(io.BytesIO(blob[start : start + view["byteLength"]]))
        moved = entry.get("extensions", {}).get("KHR_texture_transform", {})
        return (
            np.asarray(picture.convert("RGB")),
            moved.get("scale", [1, 1]),
            moved.get("offset", [0, 0]),
        )

    out = []
    for node in document["nodes"]:
        if "mesh" not in node:
            continue
        if {"translation", "rotation", "scale", "matrix"} & node.keys():
            raise ValueError("expected an unquantized GLB without node transforms")
        for primitive in document["meshes"][node["mesh"]]["primitives"]:
            picture, scale, offset = texture(document["materials"][primitive["material"]])
            uv = rows(primitive["attributes"]["TEXCOORD_0"]) * scale + offset
            out.append(
                (
                    rows(primitive["attributes"]["POSITION"]).astype(np.float32),
                    rows(primitive["indices"]).reshape(-1, 3).astype(np.uint32),
                    uv,
                    picture,
                )
            )
    return out


def _agreement(model, lidar):
    """Per frame: matched points, and their depth over the phone's own depth there.

    A ratio away from 1, or a wide spread, means the cameras are wrong, whatever the mesh
    step does next. Few points means OpenMVS will skip the frame.
    """
    import numpy as np

    rows = {}
    for image in sorted(model.images.values(), key=lambda i: i.name):
        if not image.has_pose:
            continue
        points = [p for p in image.points2D if p.has_point3D()]
        stem = Path(image.name).stem
        ratio = spread = None
        if points and f"{stem}.depth" in lidar:
            camera = model.cameras[image.camera_id]
            xyz = np.array([model.points3D[p.point3D_id].xyz for p in points])
            z = (image.cam_from_world() * xyz)[:, 2]
            depth = lidar[f"{stem}.depth"].astype(float)
            height, width = depth.shape
            at = np.array([p.xy for p in points]) * [
                width / camera.width,
                height / camera.height,
            ]
            x = np.clip(at[:, 0].astype(int), 0, width - 1)
            y = np.clip(at[:, 1].astype(int), 0, height - 1)
            sure = (lidar[f"{stem}.confidence"][y, x] >= 2) & (depth[y, x] > 0.15)
            if sure.sum() >= 10:
                quarter = np.percentile(z[sure] / depth[y, x][sure], [25, 50, 75])
                ratio = round(float(quarter[1]), 3)
                spread = round(float(quarter[2] - quarter[0]), 3)
        rows[stem] = [len(points), ratio, spread]
    return rows


def _scale(model, document, lidar):
    """Is the camera path, or the triangulation, short against the phone's LiDAR?

    `path`: the factor the path between two cameras needs for their LiDAR surfaces to lie on
    each other (point to plane, no photo depth involved), for the phone's own poses and the
    solved ones: [factor, lower and upper quartile over camera pairs, pairs]. `angle` and
    `range`: matched points' depth over LiDAR, by the widest angle between their rays and by
    LiDAR depth: [from, to, median ratio, points]. `extent`: the size of the path (m).
    """
    import numpy as np

    import capture_bundle
    import fill_depth

    phone = {
        name["name"]: capture_bundle.world_to_camera(capture_bundle.matrix(row["transform"], 4))
        for name, row in zip(document["frames"], document["arkit"], strict=True)
    }
    views = []
    for image in sorted(model.images.values(), key=lambda i: i.name):
        stem = Path(image.name).stem
        if not image.has_pose or f"{stem}.depth" not in lidar:
            continue
        depth = lidar[f"{stem}.depth"].astype(np.float32)
        good = fill_depth.trusted(depth, lidar[f"{stem}.confidence"])
        height, width = depth.shape
        camera = model.cameras[image.camera_id]
        ys, xs = np.mgrid[:height, :width]
        k = camera.calibration_matrix()
        focal = np.array([k[0, 0] * width / camera.width, k[1, 1] * height / camera.height])
        middle = np.array([k[0, 2] * width / camera.width, k[1, 2] * height / camera.height])
        points = np.dstack(
            [
                (xs + 0.5 - middle[0]) / focal[0] * depth,
                (ys + 0.5 - middle[1]) / focal[1] * depth,
                depth,
            ]
        ).astype(np.float64)
        normal = np.cross(
            np.roll(points, -2, 1) - np.roll(points, 2, 1),
            np.roll(points, -2, 0) - np.roll(points, 2, 0),
        )
        length = np.linalg.norm(normal, axis=2)
        good[:2] = good[-2:] = False
        good[:, :2] = good[:, -2:] = False
        good &= length > 0
        normal /= np.maximum(length, 1e-12)[..., None]
        pose = image.cam_from_world()
        solved = (pose.rotation.matrix(), np.asarray(pose.translation))
        views.append((points, normal, good, focal, middle, phone[image.name], solved))

    def pairs(which):
        centres = np.array([-v[which][0].T @ v[which][1] for v in views])
        found = []
        for a in range(len(views)):
            for b in range(len(views)):
                gap = np.linalg.norm(centres[a] - centres[b])
                facing = views[a][which][0][2] @ views[b][which][0][2]
                if a != b and 0.15 < gap < 1.5 and facing > 0.7:
                    found.append((a, b))
        step = max(1, len(found) // 1500)
        return found[::step]

    def path(which, start):
        chosen, factor = pairs(which), start
        for reach in (0.3, 0.2, 0.12, 0.08, 0.06, 0.06, 0.06):
            top, bottom, each = 0.0, 0.0, []
            for a, b in chosen:
                pa, _, ga, _, _, *_ = views[a]
                pb, nb, gb, focal, middle, *_ = views[b]
                (ra, ta), (rb, tb) = views[a][which], views[b][which]
                turn = rb @ ra.T
                move = tb - turn @ ta
                p = pa[ga][::23] @ turn.T
                q = p + factor * move
                q = q[q[:, 2] > 0.1]
                p = p[(p + factor * move)[:, 2] > 0.1]
                u = np.floor(q[:, 0] / q[:, 2] * focal[0] + middle[0]).astype(int)
                v = np.floor(q[:, 1] / q[:, 2] * focal[1] + middle[1]).astype(int)
                on = (u >= 0) & (v >= 0) & (u < gb.shape[1]) & (v < gb.shape[0])
                p, q, u, v = p[on], q[on], u[on], v[on]
                on = gb[v, u]
                p, q, n, target = p[on], q[on], nb[v[on], u[on]], pb[v[on], u[on]]
                near = np.abs(((q - target) * n).sum(1)) < reach
                if near.sum() < 60:
                    continue
                lever = (n @ move)[near]
                miss = ((target - p) * n).sum(1)[near]
                top += (lever * miss).sum()
                bottom += (lever * lever).sum()
                if (lever * lever).mean() > 0.05**2:
                    each.append((lever * miss).sum() / (lever * lever).sum())
            if not bottom:
                return None
            factor = top / bottom
        low, high = np.percentile(each, [25, 75]) if each else (0, 0)
        return [*(round(float(x), 4) for x in (factor, low, high)), len(each)]

    ratio, angle, distance = [], [], []
    names = {i.image_id: i for i in model.images.values()}
    for point in model.points3D.values():
        seen = [(names[e.image_id], e.point2D_idx) for e in point.track.elements]
        rays = np.array([i.projection_center() - point.xyz for i, _ in seen])
        rays /= np.linalg.norm(rays, axis=1)[:, None]
        widest = np.degrees(np.arccos(np.clip((rays @ rays.T).min(), -1, 1)))
        for image, index in seen:
            stem = Path(image.name).stem
            if f"{stem}.depth" not in lidar:
                continue
            depth = lidar[f"{stem}.depth"]
            camera = model.cameras[image.camera_id]
            x, y = image.points2D[index].xy
            u = min(int(x * depth.shape[1] / camera.width), depth.shape[1] - 1)
            v = min(int(y * depth.shape[0] / camera.height), depth.shape[0] - 1)
            if lidar[f"{stem}.confidence"][v, u] < 2 or not 0.15 < depth[v, u] < 5:
                continue
            z = (image.cam_from_world() * point.xyz.reshape(1, 3))[0, 2]
            ratio.append(z / float(depth[v, u]))
            angle.append(widest)
            distance.append(float(depth[v, u]))
    ratio, angle, distance = map(np.array, (ratio, angle, distance))

    def bins(values, edges):
        rows = []
        for low, high in zip(edges, edges[1:], strict=False):
            here = (values >= low) & (values < high)
            if here.sum() > 20:
                middle = round(float(np.median(ratio[here])), 3)
                rows.append([low, high, middle, int(here.sum())])
        return rows

    centres = np.array([-r.T @ t for r, t in phone.values()])
    return {
        "path": {
            label: [path(which, start) for start in (0.92, 1.0, 1.08)]
            for label, which in (("phone", 5), ("solved", 6))
        },
        "angle": bins(angle, (0, 1.5, 3, 6, 12, 25, 180)),
        "range": bins(distance, (0.15, 0.75, 1.5, 2.25, 3, 4, 5)),
        "extent": [round(float(v), 2) for v in np.ptp(centres, axis=0)],
    }


def _alignment(model, document, capture, directory):
    """Does each photo belong to the pose and the LiDAR filed beside it?

    `time`: how far the solved cameras are from the phone's own path when that path is read
    `n` recorded frames later (after one rigid fit): [n, median degrees, median cm]. The
    best n should be 0. `depth`: matched points' depth over the LiDAR recorded n frames
    later: [n, median ratio, median within-frame spread]. `fixed`: the median turn of the
    solved camera in the camera's own axes (degrees): not zero means a lens centre error.
    """
    import numpy as np
    import phone_depth
    from scipy.spatial.transform import Rotation

    import capture_bundle

    log = capture.frames
    kept = [round(f["timestamp"], 6) for f in document["arkit"]]
    first = next(
        i for i, f in enumerate(log) if f["transform"] == document["arkit"][0]["transform"]
    )
    start = log[first]["timestamp"]
    at = {round(f["timestamp"] - start, 6): i for i, f in enumerate(log)}
    index = {f["name"]: at[t] for f, t in zip(document["frames"], kept, strict=True)}
    images = [i for i in model.images.values() if i.has_pose]
    poses = [i.cam_from_world() for i in images]
    turn = np.array([p.rotation.matrix() for p in poses])
    centre = np.array([-r.T @ p.translation for r, p in zip(turn, poses, strict=True)])

    def path(shift):
        rows = []
        for image in images:
            n = index[image.name] + shift
            low = int(np.floor(n))
            a, b = (log[min(max(k, 0), len(log) - 1)] for k in (low, low + 1))
            ra, ta = capture_bundle.world_to_camera(capture_bundle.matrix(a["transform"], 4))
            rb, tb = capture_bundle.world_to_camera(capture_bundle.matrix(b["transform"], 4))
            part = n - low
            step = Rotation.from_matrix(rb @ ra.T).as_rotvec() * part
            rows.append(
                (
                    Rotation.from_rotvec(step).as_matrix() @ ra,
                    (1 - part) * -ra.T @ ta + part * -rb.T @ tb,
                )
            )
        return np.array([x for x, _ in rows]), np.array([x for _, x in rows])

    time_rows = []
    for shift in (-3, -2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2, 3):
        phone_turn, phone_centre = path(shift)
        world = Rotation.from_matrix(np.einsum("nji,njk->nik", turn, phone_turn)).mean()
        relative = np.einsum("nij,jk,nlk->nil", turn, world.as_matrix(), phone_turn)
        degrees = np.degrees(Rotation.from_matrix(relative).magnitude())
        moved = phone_centre @ world.as_matrix().T
        moved += np.median(centre - moved, axis=0)
        cm = 100 * np.linalg.norm(centre - moved, axis=1)
        time_rows.append(
            [shift, round(float(np.median(degrees)), 3), round(float(np.median(cm)), 2)]
        )
        if shift == 0:
            fixed = np.degrees(np.median(Rotation.from_matrix(relative).as_rotvec(), axis=0))

    depth_rows, width, height = [], 0, 0
    for shift in (-3, -2, -1, 0, 1, 2, 3):
        ratios, spreads = [], []
        for image, pose in zip(images, poses, strict=True):
            points = [p for p in image.points2D if p.has_point3D()]
            n = index[image.name] + shift
            reference = log[n].get("depth") if 0 <= n < len(log) else None
            if len(points) < 40 or not isinstance(reference, dict):
                continue
            width, height = int(reference["width"]), int(reference["height"])
            depth = phone_depth.metres(directory / reference["file"], width, height)
            camera = model.cameras[image.camera_id]
            z = (pose * np.array([model.points3D[p.point3D_id].xyz for p in points]))[:, 2]
            xy = np.array([p.xy for p in points]) / [camera.width, camera.height]
            x = np.clip((xy[:, 0] * width).astype(int), 0, width - 1)
            y = np.clip((xy[:, 1] * height).astype(int), 0, height - 1)
            real = np.nan_to_num(depth[y, x])
            sure = (real > 0.15) & (real < 5)
            if sure.sum() < 20:
                continue
            quarter = np.percentile(z[sure] / real[sure], [25, 50, 75])
            ratios.append(quarter[1])
            spreads.append(quarter[2] - quarter[0])
        if ratios:
            depth_rows.append(
                [shift, *(round(float(np.median(v)), 3) for v in (ratios, spreads)), len(ratios)]
            )
    k = np.median([f["intrinsics"] for f in document["arkit"]], axis=0)
    seconds = np.diff([f["timestamp"] for f in log])
    return {
        "time": time_rows,
        "depth": depth_rows,
        "fixed": [round(float(v), 3) for v in fixed],
        "phoneLens": [round(float(k[i]), 1) for i in (0, 4, 2, 5)],
        "solvedLens": [round(float(v), 4) for v in next(iter(model.cameras.values())).params],
        "photo": [document["arkit"][0][key] for key in ("imageWidth", "imageHeight")],
        "lidar": [width, height],
        "frameSeconds": round(float(np.median(seconds)), 4),
        "longestGap": round(float(seconds.max()), 3),
    }


def _download(prefix, target):
    import os
    from concurrent.futures import ThreadPoolExecutor

    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "auto"),
    )
    bucket = os.environ["OBJECT_STORAGE_BUCKET"]
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    keys = [o["Key"] for page in pages for o in page.get("Contents", [])]
    if not keys:
        raise ValueError(f"nothing under {prefix}")

    def get(key):
        rest = key[len(prefix) :] if prefix.endswith("/") else Path(key).name
        out = target / rest
        out.parent.mkdir(parents=True, exist_ok=True)
        client.download_file(bucket, key, str(out))

    with ThreadPoolExecutor(16) as pool:
        list(pool.map(get, keys))
    return len(keys)


@app.function(
    image=pose_image, secrets=[SECRET], cpu=4, memory=8192, timeout=7200, ephemeral_disk=524288
)
def repose(volume_id, frames, meta):
    """The recipe's pose stage from this checkout, written to the volume as `poses`."""
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import subprocess

    import arkit_ingest

    root = Path("/tmp/pose")
    _download(frames, root / "frames")
    _download(meta, root / "meta")

    class Context:
        work_dir = root / "work"

        def param(self, key, default=None):
            return default

        def input(self, key):
            return root / ("meta/frames_meta.json" if key == "frames_meta.json" else key)

        def output(self, key):
            (root / "out" / key).mkdir(parents=True, exist_ok=True)
            return root / "out" / key

        def log(self, line):
            print(line)

        def run(self, argv):
            done = subprocess.run(list(argv), cwd=self.work_dir, capture_output=True, text=True)
            if done.returncode:
                print((done.stdout + done.stderr)[-4000:])
            done.check_returncode()

    Context.work_dir.mkdir(parents=True)
    began = time.monotonic()
    outcome = arkit_ingest.pose(Context())
    with modal.Volume.from_id(volume_id).batch_upload() as batch:
        batch.put_directory(str(root / "out/poses"), "/poses")
    report = json.loads((root / "out/poses/poses.json").read_text())["refinement"]
    return {
        "seconds": round(time.monotonic() - began, 1),
        "dropped": report.get("dropped"),
        **outcome.metrics,
    }


@app.function(
    image=score_image,
    secrets=[SECRET],
    cpu=4,
    memory=16384,
    timeout=2400,
    ephemeral_disk=524288,
)
def prepare(volume_id, frames, poses, meta, upload, segments=""):
    """Frames, a pose model without the held-out frames, and the kept frames' LiDAR."""
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import shutil

    import capture_bundle
    import fill_depth
    import numpy as np
    import pycolmap

    volume = modal.Volume.from_id(volume_id)
    work = Path("/tmp/scan")
    counts = {
        "frames": _download(frames, work / "frames"),
        "meta": _download(meta, work / "meta"),
        "upload": _download(upload, work / "upload"),
    }
    if poses:
        counts["poses"] = _download(poses, work / "poses")
    else:
        (work / "poses").mkdir()
        for entry in volume.listdir("/poses", recursive=True):
            with (work / "poses" / Path(entry.path).name).open("wb") as handle:
                for chunk in volume.read_file(entry.path):
                    handle.write(chunk)
    # Members the phone sent while recording live beside the archive, as the worker
    # stages them (captures/bundles/<bundle>/live/*.hexseg).
    if segments:
        counts["segments"] = _download(segments, work / "upload" / capture_bundle.LIVE_DIR)
    document = json.loads((work / "meta/frames_meta.json").read_text())
    archive, segments = capture_bundle.bundle_input(work / "upload")
    capture = capture_bundle.unpack(archive, work / "bundle", segments)
    names = [f["name"] for f in document["frames"]]
    counts["lidar"] = fill_depth.save_lidar(
        work / "bundle", document["arkit"], names, work / "lidar.npz"
    )
    model = pycolmap.Reconstruction(str(work / "poses"))
    with np.load(work / "lidar.npz") as lidar:
        counts["agreement"] = _agreement(model, lidar)
    try:
        counts["alignment"] = _alignment(model, document, capture, work / "bundle")
    except Exception as error:  # a diagnostic must not cost the run
        counts["alignment"] = repr(error)
    try:
        with np.load(work / "lidar.npz") as lidar:
            counts["scale"] = _scale(model, document, dict(lidar))
    except Exception as error:  # a diagnostic must not cost the run
        counts["scale"] = repr(error)
    counts["error"] = round(model.compute_mean_reprojection_error(), 3)
    held = sorted(i.name for i in model.images.values() if i.has_pose)[5::10]
    for image in list(model.images.values()):
        if image.name in held:
            model.deregister_frame(image.frame_id)
    (work / "train").mkdir()
    model.write_binary(str(work / "train"))
    (work / "held.json").write_text(json.dumps(held))
    counts["held"] = len(held)
    shutil.rmtree(work / "bundle")
    shutil.rmtree(work / "upload")
    with volume.batch_upload() as batch:
        for name in ("frames", "train", *(["poses"] if poses else [])):
            batch.put_directory(str(work / name), f"/{name}")
        for name in ("lidar.npz", "held.json"):
            batch.put_file(str(work / name), f"/{name}")
    return counts


@app.function(
    image=build_image,
    gpu="L4",
    cpu=8,
    memory=32768,
    timeout=2 * 3600,
    retries=0,
    single_use_containers=True,
    ephemeral_disk=524288,
)
def build(volume_id, variants):
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import shutil
    import subprocess

    import fill_depth
    import mesh_lods

    volume = modal.Volume.from_id(volume_id)
    local = Path("/tmp/bench")
    subprocess.run(["mkdir", "-p", str(local)], check=True)

    def pull(entry):
        target = local / entry
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as handle:
            for chunk in volume.read_file(entry):
                handle.write(chunk)

    from concurrent.futures import ThreadPoolExecutor

    entries = [e.path for e in volume.listdir("/", recursive=True) if e.type.name == "FILE"]
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(pull, entries))
    saved = local / "dmaps"
    saved.mkdir()
    results = {}
    for name in variants:
        work, out = local / name / "work", local / name / "out"
        work.mkdir(parents=True)
        params = {**RECIPE, **VARIANTS[name]}
        steps = []

        class Context:
            work_dir = work
            checkpoint_dir = local / name / "checkpoint"
            log_path = local / name / "log.txt"
            attempt = 1
            seen: list = []

            def __init__(self, params):
                self.params = params

            def param(self, key, default=None):
                return self.params.get(key, default)

            def has_input(self, key):
                return key == fill_depth.LIDAR

            def input(self, key):
                return local / {"poses": "train"}.get(key, key)

            def output(self, key, out=out):
                (out / key).mkdir(parents=True, exist_ok=True)
                return out / key

            def log(self, line):
                print(line)
                self.seen.append(line)

            def run(self, argv, steps=steps, work=work):
                argv = list(argv)
                label = argv[0]
                estimated = any(saved.glob("depth*.dmap"))
                if label == "DensifyPointCloud" and "--geometric-iters" not in argv:
                    label = "estimate"
                    only = "--fusion-mode" in argv
                    if estimated:
                        for path in saved.glob("depth*.dmap"):
                            shutil.copyfile(path, work / path.name)
                        if only:
                            return
                        label = "DensifyPointCloud"
                        argv += ["--geometric-iters", "0", "--postprocess-dmaps", "0"]
                began = time.monotonic()
                with self.log_path.open("a") as log:
                    done = subprocess.run(argv, cwd=work, stdout=log, stderr=log)
                steps.append([label, round(time.monotonic() - began, 1)])
                print(name, *steps[-1], flush=True)
                if done.returncode:
                    print(self.log_path.read_text()[-4000:])
                    raise RuntimeError(f"{argv[0]} exited {done.returncode}")
                if label == "estimate":
                    for path in work.glob("depth*.dmap"):
                        shutil.copyfile(path, saved / path.name)
                    print("\n".join(self.log_path.read_text().splitlines()[-60:]))

        # The first variant must estimate depth maps alone, before any fill or fusion
        # touches them, so every variant starts from the same files.
        ctx = Context(params)
        mesh_lods.live_payload.observe = lambda context: context
        began = time.monotonic()
        try:
            outcome = mesh_lods.build(ctx)
        except Exception as error:  # one variant's failure must not lose the others
            results[name] = {"error": repr(error), "steps": steps}
            continue
        total = time.monotonic() - began
        fine = out / "real" / "lod1.glb"
        fine = fine if fine.exists() else out / "real" / "lod0.glb"
        plain = local / f"{name}.glb"
        subprocess.run(["gltfpack", "-i", str(fine), "-o", str(plain), "-noq"], check=True)
        with volume.batch_upload(force=True) as batch:
            batch.put_file(str(plain), f"/meshes/{name}.glb")
        results[name] = {
            "seconds": round(total, 1),
            "steps": steps,
            "surface": mesh_lods.ply_faces(work / "high.ply"),
            "metrics": dict(outcome.metrics),
            "log": [line for line in ctx.seen if line.startswith("lidar fill")][-1:],
        }
        shutil.rmtree(work)
        print(name, json.dumps(results[name]), flush=True)
    return results


@app.function(image=score_image, cpu=8, memory=32768, timeout=2400)
def score(volume_id, variants):
    """Per-variant picture and shape numbers, and three side-by-side pictures (JPEG)."""
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import io

    import cv2
    import numpy as np
    import open3d as o3d
    import pycolmap
    from PIL import Image

    volume = modal.Volume.from_id(volume_id)
    local = Path("/tmp/score")

    def pull(entry):
        target = local / entry
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as handle:
            for chunk in volume.read_file(entry):
                handle.write(chunk)
        return target

    held = json.loads(pull("held.json").read_text())
    for entry in volume.listdir("/poses", recursive=True):
        if entry.type.name == "FILE":
            pull(entry.path)
    model = pycolmap.Reconstruction(str(local / "poses"))
    by_name = {i.name: i for i in model.images.values()}
    lidar = np.load(pull("lidar.npz"))
    meshes = {}
    for name in variants:
        scene = o3d.t.geometry.RaycastingScene()
        kept = []
        for vertices, faces, uv, texture in _parts(pull(f"meshes/{name}.glb")):
            scene.add_triangles(o3d.core.Tensor(vertices), o3d.core.Tensor(faces))
            kept.append((faces, uv, texture))
        meshes[name] = (scene, kept)

    def render(name, origin, directions):
        scene, parts = meshes[name]
        rays = np.concatenate([np.broadcast_to(origin, directions.shape), directions], -1)
        hit = scene.cast_rays(o3d.core.Tensor(rays.astype(np.float32)))
        depth = hit["t_hit"].numpy()
        geometry = hit["geometry_ids"].numpy()
        face, bary = hit["primitive_ids"].numpy(), hit["primitive_uvs"].numpy()
        colour = np.zeros((*depth.shape, 3), np.float32)
        for index, (faces, uv, texture) in enumerate(parts):
            here = np.isfinite(depth) & (geometry == index)
            corners = uv[faces[face[here]]]
            b = bary[here]
            weights = np.stack([1 - b.sum(1), b[:, 0], b[:, 1]], 1)
            at = (corners * weights[..., None]).sum(1)
            height, width = texture.shape[:2]
            map_x = np.full(depth.shape, -1, np.float32)
            map_y = np.full(depth.shape, -1, np.float32)
            map_x[here] = at[:, 0] * width - 0.5
            map_y[here] = at[:, 1] * height - 0.5
            drawn = cv2.remap(
                texture, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            )
            colour[here] = drawn[here]
        return colour, depth

    rows = {name: {"all": [], "both": [], "cover": [], "gap": [], "hit": []} for name in variants}
    pictures = []
    for number, name in enumerate(held):
        image = by_name[name]
        camera = model.cameras[image.camera_id]
        size = (camera.width // 2, camera.height // 2)
        photo = np.asarray(
            Image.open(pull(f"frames/{name}")).convert("RGB").resize(size, Image.Resampling.BOX)
        ).astype(np.float32)
        k = camera.calibration_matrix()
        distortion = np.array(camera.params[4:8]) if len(camera.params) >= 8 else np.zeros(4)
        gx, gy = np.meshgrid(np.arange(size[0]) + 0.5, np.arange(size[1]) + 0.5)
        pixels = np.stack([gx, gy], -1).reshape(-1, 1, 2) * [
            camera.width / size[0],
            camera.height / size[1],
        ]
        flat = cv2.undistortPoints(pixels.astype(np.float64), k, distortion).reshape(-1, 2)
        local_rays = np.concatenate([flat, np.ones((len(flat), 1))], 1)
        pose = image.cam_from_world()
        rotation = pose.rotation.matrix()
        origin = -rotation.T @ pose.translation
        # Unnormalised: t_hit is then the camera's z depth.
        directions = (local_rays @ rotation).reshape(size[1], size[0], 3)
        drawn = {v: render(v, origin, directions) for v in variants}
        shared = np.logical_and.reduce([np.isfinite(d) for _, d in drawn.values()])
        stem = Path(name).stem
        truth = None
        if f"{stem}.depth" in lidar:
            raw = lidar[f"{stem}.depth"].astype(np.float32)
            sure = (lidar[f"{stem}.confidence"] >= 2) & (raw > 0.15) & (raw < 4)
            truth = cv2.resize(np.where(sure, raw, 0), size, interpolation=cv2.INTER_NEAREST)
        for variant, (colour, depth) in drawn.items():
            row = rows[variant]
            error = ((colour - photo) ** 2).mean(-1)
            row["all"].append(-10 * np.log10(error.mean() / 65025))
            if shared.any():
                row["both"].append(-10 * np.log10(error[shared].mean() / 65025))
            row["cover"].append(np.isfinite(depth).mean())
            if truth is not None:
                known = truth > 0
                gap = np.abs(depth - truth)[known]
                if not gap.size:
                    continue
                # Shape error where there is surface; holes count against "hit" only.
                if np.isfinite(gap).any():
                    row["gap"].append(np.median(gap[np.isfinite(gap)]))
                row["hit"].append((gap < 0.02).mean())
        if number in {len(held) // 4, len(held) // 2, 3 * len(held) // 4}:
            strip = np.concatenate([photo, *(c for c, _ in drawn.values())], 1)
            data = io.BytesIO()
            Image.fromarray(strip.clip(0, 255).astype(np.uint8)).save(data, "JPEG", quality=85)
            pictures.append(data.getvalue())
    table = {
        name: {
            "psnr": round(float(np.mean(r["all"])), 2),
            "psnrShared": round(float(np.mean(r["both"])), 2) if r["both"] else None,
            "frames": [
                [round(float(p), 1), round(float(c), 2)] for p, c in zip(r["all"], r["cover"])
            ],
            "covered": round(float(np.mean(r["cover"])), 4),
            "lidarMedianMm": round(1000 * float(np.mean(r["gap"])), 1) if r["gap"] else None,
            "within2cm": round(float(np.mean(r["hit"])), 4) if r["hit"] else None,
        }
        for name, r in rows.items()
    }
    return table, pictures


@app.local_entrypoint()
def main(frames, meta, upload, poses="", variants="new,nofill,old", out="mesh-bench", segments=""):
    names = variants.split(",")
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    with modal.Volume.ephemeral() as volume:
        volume_id = volume.object_id
        if not poses:
            posed = repose.remote(volume_id, frames, meta)
            (target / "pose.json").write_text(json.dumps(posed, indent=1))
            print("posed", posed)
        ready = prepare.remote(volume_id, frames, poses, meta, upload, segments)
        (target / "prepare.json").write_text(json.dumps(ready))
        print("prepared", ready)
        if not variants:
            return
        results = build.remote(volume_id, names)
        (target / "build.json").write_text(json.dumps(results, indent=1))
        built = [name for name in names if "error" not in results.get(name, {"error": 1})]
        print(json.dumps(results, indent=1))
        table, pictures = score.remote(volume_id, built)
        (target / "score.json").write_text(json.dumps(table, indent=1))
        for index, picture in enumerate(pictures):
            (target / f"held-{index}.jpg").write_bytes(picture)
        print(json.dumps(table, indent=1))
