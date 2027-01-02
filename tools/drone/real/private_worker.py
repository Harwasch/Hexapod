"""Only run under the isolated comparison launcher. Silence all third party diagnostics."""

import os
import resource
import runpy
import sys
import tempfile
from pathlib import Path

if not sys.flags.isolated or Path.cwd() != Path("/out"):
    raise SystemExit(2)
with open(os.devnull, "wb") as null:
    os.dup2(null.fileno(), 1)
    os.dup2(null.fileno(), 2)
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
cap = 500_000_000 if hard == resource.RLIM_INFINITY else min(500_000_000, hard)
resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))
os.umask(0o077)
base = Path(sys.argv[1])
tempfile.tempdir = str(base)
os.environ["TMPDIR"] = str(base)
os.environ["HOME"] = str(base)
sys.path.insert(0, "/out/lib")
import numpy as np
import pycolmap as pc

if sys.argv[2] == "reference":
    # Use the same SIFT, per-reference ratio and pose checks as TUM.
    sys.argv = [sys.argv[0], str(base / "input"), "private"]
    with (base / "output").open("w") as stream:
        sys.stdout = stream
        runpy.run_path(
            str(Path(__file__).with_name("colmap_worker.py")), run_name="__main__"
        )
    sys.stdout = sys.__stdout__
    raise SystemExit(0)


def reconstruct(directory):
    source = directory / "frames"
    db = directory / "model.db"
    dest = directory / "model"
    dest.mkdir()
    reader = pc.ImageReaderOptions()
    reader.camera_model = "SIMPLE_PINHOLE"
    reader.default_focal_length_factor = 0.95
    feat = pc.FeatureExtractionOptions()
    feat.num_threads = 2
    feat.sift.max_num_features = 900
    pc.extract_features(
        db,
        source,
        camera_mode=pc.CameraMode.SINGLE,
        reader_options=reader,
        extraction_options=feat,
        device=pc.Device.cpu,
    )
    match = pc.FeatureMatchingOptions()
    match.num_threads = 2
    pairs = pc.SequentialPairingOptions()
    pairs.num_threads = 1
    pairs.overlap = 6
    pairs.quadratic_overlap = False
    pc.match_sequential(
        db, matching_options=match, pairing_options=pairs, device=pc.Device.cpu
    )
    opts = pc.IncrementalPipelineOptions()
    opts.num_threads = 2
    opts.mapper.num_threads = 2
    opts.random_seed = 7
    opts.multiple_models = False
    opts.min_model_size = 4
    opts.mapper.init_min_tri_angle = 4
    opts.mapper.init_min_num_inliers = 40
    opts.ba_global_max_refinements = 2
    opts.ba_global_max_num_iterations = 20
    opts.max_runtime_seconds = 420
    models = pc.incremental_mapping(db, source, dest, options=opts)
    if not models:
        return np.empty((0, 16))
    best = max(models.values(), key=lambda m: m.num_reg_images())
    rows = []
    for ident in best.reg_image_ids():
        image = best.image(ident)
        camera = best.camera(image.camera_id)
        rows.append(
            [
                int(Path(image.name).stem),
                *camera.params,
                *image.cam_from_world().inverse().matrix().ravel(),
            ]
        )
    return np.array(sorted(rows)).reshape(-1, 16)


for name in ("scan", "full"):
    np.save(base / (name + ".npy"), reconstruct(base / name), allow_pickle=False)
