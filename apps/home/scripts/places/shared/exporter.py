"""Use the page's encoder. Compute bounds from the stream the GPU will actually see."""

import json
import subprocess
from pathlib import Path

import numpy as np

from .geometry import K


def export(m, path, uv=None, normals=None):
    kit = uv is None
    p = np.array(m.verts) * (1 if kit else K)
    lo, hi = (float(p.min()), float(p.max())) if kit else (p.min(axis=0), p.max(axis=0))
    data = np.rint(65535 * (p - lo) / (hi - lo)).astype("<u2")
    back = lo + data.astype(float) * (hi - lo) / 65535
    parts, idx = ({} if kit else []), []
    for name, faces in m.parts.items():
        t = np.array(faces).ravel()
        at = len(idx)
        if kit:
            parts[name] = [at, len(t)]
        else:
            v = back[t]
            parts.append(
                {
                    "name": name,
                    "start": at,
                    "count": len(t),
                    "min": v.min(axis=0).tolist(),
                    "max": v.max(axis=0).tolist(),
                }
            )
        idx.extend(t)
    full = len(idx)
    if not kit and m.distant:
        for part in parts:
            if part["name"] in m.distant:
                far = np.array(m.distant[part["name"]])
                if far.dtype == bool:
                    # A subset of opaque triangles can share a prefix with
                    # the full mesh. Partition after baking to keep the light
                    # and the complete set of triangles unchanged.
                    start = part["start"]
                    faces = np.asarray(m.parts[part["name"]])
                    ordered = np.vstack((faces[far], faces[~far]))
                    idx[start : start + part["count"]] = ordered.ravel()
                    part["distant"] = {"start": start, "count": int(far.sum()) * 3}
                    continue
                far = far.ravel()
                part["distant"] = {"start": len(idx), "count": len(far)}
                idx.extend(far)
    if kit:
        assert len(data) < 65536
        streams = [
            np.c_[data, np.zeros(len(data), "<u2")],
            np.c_[np.rint(normals * 127), np.zeros(len(data))].astype("i1"),
            np.c_[np.clip(m.colors, 0, 255), np.full(len(data), 60)].astype("u1"),
            np.asarray(idx, "<u2"),
        ]
    else:
        streams = [
            data,
            np.rint(uv * (65535 / 2048)).astype("<u2"),
            np.asarray(idx, "<u4"),
        ]
        lo, hi = lo.tolist(), hi.tolist()
    meta = {"verts": len(data), "idx": len(idx), "lo": lo, "hi": hi, "parts": parts}
    if len(idx) > full:
        meta["full"] = full
    if kit:
        meta["rimLight"] = True
    if any(q[3] == "twig" for q in m.charts):
        meta["sprigs"] = True
    raw = json.dumps(meta).encode() + b"\n" + b"".join(s.tobytes() for s in streams)
    subprocess.run(
        ["node", Path(__file__).with_name("pack.mjs"), path], input=raw, check=True
    )
    print(
        path.name,
        len(data),
        "vertices",
        len(idx) // 3,
        "triangles",
        path.stat().st_size,
        "bytes",
        flush=True,
    )


def normals(m):
    p = np.asarray(m.verts)
    tris = np.concatenate(list(m.parts.values()))
    a, b, c = p[tris].transpose(1, 0, 2)
    n = np.cross(b - a, c - a)
    v = np.zeros_like(p)
    for col in tris.T:
        np.add.at(v, col, n)
    return v / np.maximum(1e-10, np.linalg.norm(v, axis=1, keepdims=True))
