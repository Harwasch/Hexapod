"""A tiny analytic RGB-D fixture. All coordinates are invented, in metres."""

import json
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

K = (0.72, 0.96, 0.5, 0.5)
POSE = (0, 0, 0, 0, 0, 0, 1)


def room(t: float, width: int = 80, table: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Ray/box intersection, no rasterization or fusion code in the oracle."""
    height = width * 3 // 4
    rotation = Rotation.from_euler("y", -0.15 * t)
    eye = np.array([0.35 * t, 0.08 * t, 0.0])
    y, x = np.mgrid[:height, :width]
    rays = (
        np.stack(
            [
                ((x + 0.5) / width - K[2]) / K[0],
                (K[3] - (y + 0.5) / height) / K[1],
                -np.ones_like(x),
            ],
            axis=-1,
        )
        @ rotation.as_matrix().T
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        a = ([-1.4, -1, -2.5] - eye) / rays
        b = ([1.4, 1.1, 1] - eye) / rays
        z = np.maximum(a, b).min(axis=2)
        points = eye + z[..., None] * rays
        window = (
            (points[..., 2] < -2.49)
            & (abs(points[..., 0] - 0.55) < 0.34)
            & (abs(points[..., 1] - 0.42) < 0.35)
        )
        z[window] = np.inf
        if table:
            # A slab and two legs in front of the wall.
            for left, right, bottom, top in [
                (-0.65, 0.4, -0.38, -0.24),
                (-0.6, -0.51, -1, -0.38),
                (0.26, 0.35, -1, -0.38),
            ]:
                a = ([left, bottom, -1.85] - eye) / rays
                b = ([right, top, -1.17] - eye) / rays
                near = np.minimum(a, b).max(axis=2)
                far = np.maximum(a, b).min(axis=2)
                z = np.where((near > 0) & (near < far), np.minimum(z, near), z)
    return np.r_[eye, rotation.as_quat()], np.where(np.isfinite(z), z * 1000, 0).round().astype(
        np.uint16
    )


def bundle(path: Path, frames: int = 16) -> None:
    """Write just the invented frame log and its raw pipeline planes."""
    path.mkdir(parents=True, exist_ok=True)
    with (path / "frames.jsonl").open("w") as log:
        for i, t in enumerate(np.linspace(-1, 1, frames)):
            pose, mm = room(t, 256)
            h, w = mm.shape
            transform = np.eye(4)
            transform[:3, :3] = Rotation.from_quat(pose[3:]).as_matrix()
            transform[:3, 3] = pose[:3]
            confidence = np.where(mm > 0, 2, 0).astype("u1")
            confidence[40:60, 40:60] = 1
            (mm.astype("f") / 1000).tofile(path / f"{i}.f32")
            confidence.tofile(path / f"{i}.u8")
            row = {
                "index": i,
                "timestamp": i / 15,
                "trackingState": "normal",
                "transform": transform.ravel().tolist(),
                "imageWidth": 4 * w,
                "imageHeight": 4 * h,
                "intrinsics": [K[0] * 4 * w, 0, 2 * w, 0, K[1] * 4 * h, 2 * h, 0, 0, 1],
                "depth": {"file": f"{i}.f32", "confidence": f"{i}.u8", "width": w, "height": h},
            }
            print(json.dumps(row), file=log)
    _mesh_fixture(path)


def _mesh_fixture(path: Path) -> None:
    """One invented wall patch in both formats, with one stale batch."""
    from protocol import Packet

    v = np.array([[-1, -0.5, -2.5], [0, -0.5, -2.5], [0, 0.7, -2.5], [-1, 0.7, -2.5]], "<f4")
    faces = (0, 1, 2, 0, 2, 3)
    (path / "previews").mkdir(exist_ok=True)
    heads = []
    for version, offset in enumerate([0.0, 1.2], 1):
        key = f"mesh:synthetic:{version}"
        xyz = v + [0, 0, offset]
        packet = Packet("add", version * 100, tuple(xyz.ravel()), anchor=version, indices=faces)
        (path / "previews" / str(version)).write_bytes(packet.encode())
        heads.append({"id": key, "class": "chunk", "layer": "mesh", "version": version})
    (path / "snapshot.json").write_text(json.dumps({"elements": heads}))
    header = b"""ply
format binary_little_endian 1.0
element vertex 4
property float x
property float y
property float z
element face 2
property list uchar uint vertex_indices
property uchar classification
end_header
"""
    binary = (
        header
        + v.tobytes()
        + b"".join(b"\x03" + f.tobytes() + b"\x00" for f in np.array(faces, "<u4").reshape(-1, 3))
    )
    (path / "session.bin").write_bytes(binary)
    anchor = "00000000-0000-4000-8000-000000000001"
    pose = {"origin": [0, 0, 0], "x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1]}
    events = [
        {"anchors": {"time": 10, "removed": [], "changed": [anchor, pose]}},
        {"mesh": {"time": 10, "anchor": anchor, "ply": {"offset": 0, "bytes": len(binary)}}},
    ]
    (path / "session.jsonl").write_text("".join(json.dumps({"event": e}) + "\n" for e in events))
