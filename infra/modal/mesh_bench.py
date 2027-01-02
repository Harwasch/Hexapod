"""Time and score mesh builds of ONE real scan. Reads R2 inside Modal; publishes nothing.

    modal run infra/modal/mesh_bench.py --frames runs/<job>/.../normalize/frames/ \
        --poses runs/<job>/.../pose/poses/ --meta runs/<job>/.../normalize/frames_meta.json \
        --upload captures/<...>/ [--segments captures/bundles/<bundle>/live/] \
        [--variants old,new,nofill]

Leave --poses out to run this checkout's pose stage on the frames first, as the recipe does;
with --tracked it keeps the phone's own cameras instead of solving them, and with
--pairs tracked it matches only the photos those cameras say see the same things.
--true-path first puts the phone's path right from its LiDAR, as the recipe's first step does.
With --numbers no model and no picture of the scan leaves Modal, only times and scores.

Every tenth frame is held out of the pose model the build sees, so it reaches neither
depth nor texture. Photo depth is estimated once and shared. Each variant runs the real
stage (`mesh_lods.build`), and what is scored is the published lod 1 GLB. Variants whose
params up to the fused point cloud are the same also share that cloud:

- picture: PSNR of the held-out photos over pixels every variant covers, and over all
  pixels (a hole is black), so a variant cannot win by leaving holes;
- shape: the held-out frames' own confident LiDAR against the surface's depth, also on thin
  things and next to depth edges alone, which an average over walls hides.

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
    from mesh_image import base, without_gpu

    ROOT = HERE.parents[1]

    def _code(image: modal.Image) -> modal.Image:
        return (
            image.env({"PYTHONUNBUFFERED": "1", "QT_QPA_PLATFORM": "offscreen"})
            .add_local_dir(ROOT / "tools/pipeline", "/opt/pipeline", ignore=IGNORE)
            .add_local_dir(ROOT / "tools/captures", "/opt/captures", ignore=IGNORE)
        )

    tools = base.pip_install("numpy==2.5.3", "scipy==1.18.1", *PINS)
    build_image, build_cpu_image = _code(tools), _code(without_gpu(tools))
    score_image = _code(
        modal.Image.debian_slim("3.12")
        .apt_install("libgl1", "libgomp1", "libglib2.0-0", "libx11-6")
        .pip_install("pycolmap==4.2.0", "scipy", "open3d==0.19.0", *PINS)
    )
else:
    build_image = build_cpu_image = score_image = pose_image = None

SECRET = modal.Secret.from_name("twin-object-storage")
DATA = Path("/data")
#: The production recipe's surface (recipes/photo-mesh.yaml) before `areas`, then Focus area's settings.
CURRENT = {
    "fill_lidar": True,
    "surface_triangles": 1_000_000,
    "refine": False,
    "true_scale": True,
    "point_spacing": 4,
}
AREA = {
    **CURRENT,
    "densify_resolution_level": 0,
    "surface_triangles": 0,
    "point_spacing": None,
    "refine": True,
    "refine_resolution_level": 0,
    "max_texture_size": 8192,
    "fine_texture": None,
    "focus_lod": 2,
}
VARIANTS = {
    # Today's recipe, but with the bench container's cores.
    "old": {},
    "new": {"fill_lidar": True, "surface_triangles": 1_000_000, "refine": False},
    "sized": {
        "fill_lidar": True,
        "surface_triangles": 1_000_000,
        "refine": False,
        "true_scale": True,
    },
    "sparse": {
        "fill_lidar": True,
        "surface_triangles": 1_000_000,
        "refine": False,
        "true_scale": True,
        "point_spacing": 4,
    },
    # The surface in four parts side by side (surface_areas.py): today's recipe.
    "areas": {**CURRENT, "areas": 4},
    # The same, and the finished model cut into detail blocks.
    "blocks": {**CURRENT, "areas": 4, "detail_blocks": True},
    "areas6": {**CURRENT, "areas": 4, "point_spacing": 6},
    # As it was: every area reads the whole cloud, so a long scan got two.
    "uncut": {**CURRENT, "areas": 4, "uncut": True},
    "uncut2": {**CURRENT, "areas": 2, "uncut": True},
    # No photo depth: the phone's LiDAR surface, painted with the photos. CPU only.
    "quick": {"fill_lidar": True, "refine": False, "true_scale": True, "surface": "lidar"},
    # Focus area on the same photos and cameras: the whole room then cropped, or only the
    # area (focus_region.py). Both get one sphere in the middle of the scan.
    "focus-whole": {**AREA, "whole": True},
    "focus": AREA,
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
    """(vertices, faces, uv, texture, tint) of each primitive in an unquantized gltfpack GLB.
    `tint`: linear vertex colours (paint_gaps), or None.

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
        kind = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[accessor["componentType"]]
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[accessor["type"]]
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
            tint = primitive["attributes"].get("COLOR_0")
            if tint is not None:
                stored = rows(tint)
                tint = stored[:, :3].astype(np.float32)
                if stored.dtype.kind == "u":
                    tint /= np.iinfo(stored.dtype).max
            out.append(
                (
                    rows(primitive["attributes"]["POSITION"]).astype(np.float32),
                    rows(primitive["indices"]).reshape(-1, 3).astype(np.uint32),
                    uv,
                    picture,
                    tint,
                )
            )
    return out


def _narrow(depth):
    """Pixels of LiDAR depth on thin near things, and next to an edge between two depths."""
    import cv2
    import numpy as np

    window = np.ones((9, 9), np.uint8)
    # Beside pixels the LiDAR saw nothing in, neither can be told.
    known = cv2.erode((depth > 0).astype(np.uint8), window) > 0
    thin = cv2.morphologyEx(depth, cv2.MORPH_CLOSE, window) > 1.05 * depth
    window = window[:5, :5]
    edge = cv2.dilate(depth, window) > 1.1 * cv2.erode(depth, window)
    return thin & known, edge & known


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


def _scale(poses, document, lidar):
    """`true_scale.measure`, and what its factor does to the fit with the live LiDAR mesh.

    `fit`: median gap (m) and median ratio between the matched points' depth and the LiDAR,
    seen from the phone's own uncorrected poses, where the live mesh was drawn: as solved,
    then grown by the factor of the matched points and by the factor of the path.
    """
    import dataclasses

    import numpy as np

    import capture_bundle
    import sfm
    import true_scale

    report = true_scale.measure(poses, lidar)
    model = sfm.read_model(poses)
    phone = {}
    for name, row in zip(document["frames"], document["arkit"], strict=True):
        phone[name["name"]] = capture_bundle.world_to_camera(
            capture_bundle.matrix(row.get("phoneTransform", row["transform"]), 4)
        )

    class Phone:
        def __init__(self, image):
            self.id, self.name, self.camera_id = image.id, image.name, image.camera_id
            self.rotation, self.tvec = phone[image.name]

    images = [Phone(image) for image in model.images]
    cameras = {c.id: c for c in model.cameras}
    points = sfm.read_points3d(poses / "points3D.bin")
    centre = np.array(report["centre"])
    report["fit"] = {}
    for label in ("solved", "points", "path"):
        factor = report.get(label, 1.0) or 1.0
        grown = dataclasses.replace(points, xyz=centre + factor * (points.xyz - centre))
        rows, _, _ = true_scale.observed(grown, images, cameras, lidar)
        gap, ratio = np.abs(rows[:, 0] - rows[:, 1]), rows[:, 0] / rows[:, 1]
        report["fit"][label] = [round(float(np.median(v)), 4) for v in (gap, ratio)]
    centres = model.centres()
    report["extent"] = [round(float(v), 2) for v in np.ptp(centres, axis=0)]
    return report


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
    phone = [f.get("phoneTransform", f["transform"]) for f in document["arkit"]]
    first = next(i for i, f in enumerate(log) if f["transform"] == phone[0])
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
def repath(volume_id, meta, upload, segments=""):
    """The frame log with the phone's path put right (true_path.py), kept on the volume."""
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import arkit_ingest
    import capture_bundle
    import fill_depth

    work = Path("/tmp/path")
    _download(meta, work / "meta")
    _download(upload, work / "upload")
    if segments:
        _download(segments, work / "upload" / capture_bundle.LIVE_DIR)
    archive, parts = capture_bundle.bundle_input(work / "upload")
    capture_bundle.unpack(archive, work / "bundle", parts)
    source = work / "meta/frames_meta.json"
    document = json.loads(source.read_text())
    names = [f["name"] for f in document["frames"]]
    capture = capture_bundle.read_bundle(work / "bundle")
    began = time.monotonic()
    rows, report = arkit_ingest.correct_path(capture)
    took = round(time.monotonic() - began, 1)
    # The run's rows are the log's own, renumbered.
    at = {json.dumps(row["transform"]): n for n, row in enumerate(capture.frames)}
    for row in document["arkit"]:
        new = rows[at[json.dumps(row["transform"])]]
        row.update({key: new[key] for key in ("transform", "phoneTransform") if key in new})
    source.write_text(json.dumps(document))
    fill_depth.save_lidar(work / "bundle", document["arkit"], names, work / "lidar.npz")
    with modal.Volume.from_id(volume_id).batch_upload(force=True) as batch:
        batch.put_file(str(source), "/repath/frames_meta.json")
        batch.put_file(str(work / "lidar.npz"), "/repath/lidar.npz")
    return {"seconds": took, **report}


def _meta(volume_id, meta, target):
    """The run's own frame log, or what `repath` left (LiDAR too) when `meta` is empty."""
    if meta:
        return _download(meta, target)
    target.mkdir(parents=True, exist_ok=True)
    for name in ("frames_meta.json", "lidar.npz"):
        with (target / name).open("wb") as handle:
            for chunk in modal.Volume.from_id(volume_id).read_file(f"repath/{name}"):
                handle.write(chunk)
    return 2


@app.function(
    image=pose_image, secrets=[SECRET], cpu=4, memory=8192, timeout=7200, ephemeral_disk=524288
)
def repose(volume_id, frames, meta, scale_limit=0.0, solve=True, pairs=""):
    """The recipe's pose stage from this checkout, written to the volume as `poses`.

    `scale_limit`: stand-in for `arkit_refine.MAX_SCALE_DELTA`, to see what a refinement
    the real limit refuses is worth. `solve` off: the phone's own cameras, as the build
    during a scan uses them. `pairs`: the pose stage's param of that name.
    """
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import subprocess

    import arkit_ingest

    if scale_limit:
        source = Path("/opt/pipeline/arkit_refine.py")
        text = source.read_text()
        line = next(x for x in text.splitlines() if x.startswith("MAX_SCALE_DELTA = "))
        source.write_text(text.replace(line, f"MAX_SCALE_DELTA = {scale_limit}"))
        arkit_ingest.arkit_refine.MAX_SCALE_DELTA = scale_limit
    root = Path("/tmp/pose")
    _download(frames, root / "frames")
    _meta(volume_id, meta, root / "meta")

    class Context:
        work_dir = root / "work"

        def param(self, key, default=None):
            given = {"solve": solve, "pairs": pairs or None, "threads": 8 if pairs else 4}
            return given.get(key, default)

        def input(self, key):
            return root / (f"meta/{key}" if key != "frames" else key)

        def has_input(self, key):
            return self.input(key).exists()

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
    with modal.Volume.from_id(volume_id).batch_upload(force=True) as batch:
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
        "meta": _meta(volume_id, meta, work / "meta"),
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
        work / "bundle", document["arkit"], names, work / "lidar.npz", capture.frames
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
            counts["scale"] = _scale(work / "poses", document, dict(lidar))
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


def _build(volume_id, variants):
    sys.path[:0] = ["/opt/pipeline", "/opt/captures"]
    import io
    import os
    import re
    import shutil
    import subprocess

    import fill_depth
    import focus_region
    import mesh_lods
    import numpy as np
    import sfm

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
    photos = focus_region.photos
    results = {}
    for name in variants:
        work, out = local / name / "work", local / name / "out"
        work.mkdir(parents=True)
        params = {**RECIPE, **VARIANTS[name]}
        steps = []
        # Depth maps are shared by variants with the same photos and resolution.
        near = name.startswith("focus") and not params.get("whole")
        saved = local / f"dmaps{params['densify_resolution_level']}{'near' if near else ''}"
        saved.mkdir(exist_ok=True)
        if name.startswith("focus"):
            points = sfm.read_points3d(local / "train/points3D.bin").xyz
            params["focus"] = {"center": np.median(points, axis=0).tolist(), "radiusM": 0.8}
            focus_region.photos = photos if near else lambda *_: ([], [])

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

            def run(self, argv, steps=steps, work=work, saved=saved):
                argv = list(argv)
                label = argv[0]
                estimated = any(saved.glob("depth*.dmap"))
                if "--import-roi-file" in argv:
                    label = "region"
                elif label == "DensifyPointCloud" and "--geometric-iters" not in argv:
                    label = "estimate"
                    only = "--fusion-mode" in argv
                    if estimated:
                        for path in saved.glob("depth*.dmap"):
                            shutil.copyfile(path, work / path.name)
                        if only:
                            return
                        label = "DensifyPointCloud"
                        argv += ["--geometric-iters", "0", "--postprocess-dmaps", "0"]
                same = [bool(self.params.get(key)) for key in ("fill_lidar", "true_scale")]
                fused = saved / f"fused{same}"
                if label == "DensifyPointCloud" and fused.exists():
                    for path in fused.iterdir():
                        shutil.copyfile(path, work / path.name)
                    return
                if self.params.get("uncut") and "-p" in argv:
                    at = argv.index("-p")
                    argv[at : at + 2] = ["--integrate-only-roi", "1"]
                began = time.monotonic()
                with self.log_path.open("a") as log:
                    process = subprocess.Popen(argv, cwd=work, stdout=log, stderr=log)
                    _, status, used = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(status)
                seconds = round(time.monotonic() - began, 1)
                steps.append([label, seconds, f"{used.ru_maxrss / 2**20:.1f} GB"])
                print(name, *steps[-1], flush=True)
                if process.returncode:
                    print(self.log_path.read_text()[-4000:])
                    raise RuntimeError(f"{argv[0]} exited {process.returncode}")
                if label == "DensifyPointCloud":
                    fused.mkdir()
                    for path in work.glob("dense.*"):
                        shutil.copyfile(path, fused / path.name)
                if label in ("DensifyPointCloud", "ReconstructMesh"):
                    # Where the time goes inside the two slow CPU steps.
                    print("\n".join(self.log_path.read_text().splitlines()[-60:]), flush=True)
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
        levels = (out / "real" / "lod2.glb", fine, out / "real" / "lod0.glb")
        fine = next(path for path in levels if path.exists())
        plain = local / f"{name}.glb"
        subprocess.run(["gltfpack", "-i", str(fine), "-o", str(plain), "-noq"], check=True)
        with volume.batch_upload(force=True) as batch:
            batch.put_file(str(plain), f"/meshes/{name}.glb")
            size = json.loads(outcome.metrics.get("trueScale", "{}"))
            batch.put_file(io.BytesIO(json.dumps(size).encode()), f"/meshes/{name}.json")
        # Each surface program's own log: how long it read, inserted, weighed and cut.
        told = re.compile(r"\] +((?:Point-cloud|Delaunay|Mesh reconstruction) .*)")
        phases = [
            told.findall(path.read_text(errors="replace"))
            for path in sorted(work.glob("ReconstructMesh-*.log"))
        ]
        results[name] = {
            "seconds": round(total, 1),
            "phases": phases,
            "steps": steps,
            "surface": mesh_lods.ply_faces(work / "high.ply"),
            "metrics": dict(outcome.metrics),
            "log": [
                line for line in ctx.seen if line.startswith(("lidar fill", "focus:", "areas:"))
            ],
        }
        shutil.rmtree(work)
        print(name, json.dumps(results[name]), flush=True)
    return results


BUILD = {"timeout": 3 * 3600, "retries": 0, "single_use_containers": True}
build = app.function(
    image=build_image, gpu="L4", cpu=8, memory=32768, ephemeral_disk=524288, name="build", **BUILD
)(_build)
#: `--cpu`: the quick variant on the machine production uses for it (`cpu8`).
build_cpu = app.function(
    image=build_cpu_image, cpu=8, memory=16384, ephemeral_disk=524288, name="build_cpu", **BUILD
)(_build)


def _plan(render, name, model):
    """The mesh from straight above, cut a little over the cameras, 1 cm a pixel (JPEG)."""
    import io

    import numpy as np
    from PIL import Image

    centres = np.array([i.projection_center() for i in model.images.values() if i.has_pose])
    low, high = centres.min(0) - 3.5, centres.max(0) + 3.5
    x, z = np.meshgrid(np.arange(low[0], high[0], 0.01), np.arange(low[2], high[2], 0.01))
    origins = np.stack([x, np.full_like(x, np.median(centres[:, 1]) + 0.25), z], -1)
    colour, _ = render(name, origins, np.broadcast_to([0.0, -1.0, 0.0], origins.shape))
    data = io.BytesIO()
    Image.fromarray(colour.clip(0, 255).astype(np.uint8)).save(data, "JPEG", quality=88)
    return data.getvalue()


@app.function(image=score_image, cpu=8, memory=32768, timeout=2400)
def score(volume_id, variants, draw=True):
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
    meshes, sizes = {}, {}
    for name in variants:
        scene = o3d.t.geometry.RaycastingScene()
        kept = []
        for vertices, faces, uv, texture, tint in _parts(pull(f"meshes/{name}.glb")):
            scene.add_triangles(o3d.core.Tensor(vertices), o3d.core.Tensor(faces))
            kept.append((faces, uv, texture, tint))
        meshes[name] = (scene, kept)
        sizes[name] = json.loads(pull(f"meshes/{name}.json").read_text())

    def render(name, origin, directions):
        scene, parts = meshes[name]
        # A resized mesh is seen from cameras moved apart by the same factor.
        middle = np.array(sizes[name].get("centre", [0, 0, 0]))
        origin = middle + sizes[name].get("factor", 1.0) * (origin - middle)
        rays = np.concatenate([np.broadcast_to(origin, directions.shape), directions], -1)
        hit = scene.cast_rays(o3d.core.Tensor(rays.astype(np.float32)))
        depth = hit["t_hit"].numpy()
        geometry = hit["geometry_ids"].numpy()
        face, bary = hit["primitive_ids"].numpy(), hit["primitive_uvs"].numpy()
        colour = np.zeros((*depth.shape, 3), np.float32)
        for index, (faces, uv, texture, tint) in enumerate(parts):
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
            shown = drawn[here].astype(np.float32)
            if tint is not None:
                # Painted faces sample a white spot, so near enough: tint in linear light.
                linear = (tint[faces[face[here]]] * weights[..., None]).sum(1)
                shown *= np.clip(linear, 0, 1) ** (1 / 2.2)
            colour[here] = shown
        return colour, depth

    rows = {
        name: {key: [] for key in ("all", "both", "cover", "gap", "hit", "ratio", "thin", "edge")}
        for name in variants
    }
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
            thin, edge = (
                cv2.resize(part.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) > 0
                for part in _narrow(raw)
            )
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
                    row["ratio"].append(np.median((depth[known] / truth[known])[np.isfinite(gap)]))
                row["hit"].append((gap < 0.02).mean())
                for key, part in (("thin", thin), ("edge", edge)):
                    row[key].append(gap[part[known]] < 0.02)
        if draw and number in {len(held) // 4, len(held) // 2, 3 * len(held) // 4}:
            strip = np.concatenate([photo, *(c for c, _ in drawn.values())], 1)
            data = io.BytesIO()
            Image.fromarray(strip.clip(0, 255).astype(np.uint8)).save(data, "JPEG", quality=85)
            pictures.append(data.getvalue())
    if draw:
        pictures += [_plan(render, name, model) for name in variants]
    table = {
        name: {
            "psnr": round(float(np.mean(r["all"])), 2),
            "psnrShared": round(float(np.mean(r["both"])), 2) if r["both"] else None,
            "frames": [
                [round(float(p), 1), round(float(c), 2)] for p, c in zip(r["all"], r["cover"])
            ],
            "covered": round(float(np.mean(r["cover"])), 4),
            "lidarMedianMm": round(1000 * float(np.mean(r["gap"])), 1) if r["gap"] else None,
            "lidarRatio": round(float(np.median(r["ratio"])), 4) if r["ratio"] else None,
            "within2cm": round(float(np.mean(r["hit"])), 4) if r["hit"] else None,
            **{
                f"{key}Within2cm": round(float(np.concatenate(r[key]).mean()), 4)
                for key in ("thin", "edge")
                if sum(map(len, r[key]))
            },
        }
        for name, r in rows.items()
    }
    return table, pictures


@app.local_entrypoint()
def main(
    frames,
    meta,
    upload,
    poses="",
    variants="new,nofill,old",
    out="mesh-bench",
    segments="",
    solves: int = 0,
    scale_limit: float = 0.0,
    tracked: bool = False,
    cpu: bool = False,
    numbers: bool = False,
    pairs: str = "",
    true_path: bool = False,
):
    names = [name for name in variants.split(",") if name]
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    if solves:
        # Only the cameras, that many times side by side: how much does the solve vary?
        with modal.Volume.ephemeral() as volume:
            calls = [
                repose.spawn(volume.object_id, frames, meta, scale_limit, True, pairs)
                for _ in range(solves)
            ]
            found = [call.get() for call in calls]
        (target / "solves.json").write_text(json.dumps(found, indent=1))
        print(json.dumps(found, indent=1))
        return
    with modal.Volume.ephemeral() as volume:
        volume_id = volume.object_id
        if true_path:
            found = repath.remote(volume_id, meta, upload, segments)
            (target / "path.json").write_text(json.dumps(found, indent=1))
            print("path", found)
            meta = ""
        if not poses:
            posed = repose.remote(volume_id, frames, meta, scale_limit, not tracked, pairs)
            (target / "pose.json").write_text(json.dumps(posed, indent=1))
            print("posed", posed)
        ready = prepare.remote(volume_id, frames, poses, meta, upload, segments)
        (target / "prepare.json").write_text(json.dumps(ready))
        print("prepared", ready)
        if not names:
            return
        results = (build_cpu if cpu else build).remote(volume_id, names)
        (target / "build.json").write_text(json.dumps(results, indent=1))
        built = [name for name in names if "error" not in results.get(name, {"error": 1})]
        print(json.dumps(results, indent=1))
        for name in [] if numbers else built:
            with (target / f"{name}.glb").open("wb") as handle:
                for chunk in volume.read_file(f"meshes/{name}.glb"):
                    handle.write(chunk)
        table, pictures = score.remote(volume_id, built, not numbers)
        (target / "score.json").write_text(json.dumps(table, indent=1))
        for index, picture in enumerate(pictures):
            (target / f"held-{index}.jpg").write_bytes(picture)
        print(json.dumps(table, indent=1))
