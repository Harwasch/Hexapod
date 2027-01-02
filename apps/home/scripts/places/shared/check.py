"""Validate the shipped quantised streams, including when another bake changes the bounding box."""

import json
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np

from .geometry import K, Model


def state(folder, date, scene, ground, sites, clearance):
    data = subprocess.check_output(
        ["node", Path(__file__).with_name("unpack.mjs"), folder / (date + ".mesh")]
    )
    head, buf = data.split(b"\n", 1)
    meta = json.loads(head)
    parts = meta["parts"]
    n = meta["verts"]
    pos = np.frombuffer(buf, dtype="<u2", count=n * 3).reshape(-1, 3)
    tri = np.frombuffer(buf, dtype="<u4", offset=n * 10).reshape(-1, 3)
    span = np.subtract(meta["hi"], meta["lo"])
    v = np.array(meta["lo"]) + pos.astype(float) * span / 65535
    eps = span / (65535 * K)

    def group(p):
        return tri[p["start"] // 3 : (p["start"] + p["count"]) // 3]

    box = {}
    contacts = 0
    for p in parts:
        name = p["name"]
        f = group(p)
        verts = v[np.unique(f)]
        lo, hi = verts.min(axis=0), verts.max(axis=0)
        assert np.array_equal(lo, np.array(p["min"]))
        assert np.array_equal(hi, np.array(p["max"]))
        box[name] = (lo / K, hi / K)
        movable = name in scene.movable
        job = name.startswith(("weed_", "litter_", "native_"))
        if movable or job:
            edges = Counter(
                tuple(sorted((a, b)))
                for face in f
                for a, b in zip(face, face[[1, 2, 0]])
            )
            assert set(edges.values()) == {2}, (name, "not closed")
            xyz = verts / K
            dz = xyz[:, 2] - ground(*xyz[:, :2].T)
            if name.startswith(("weed_", "native_")):
                assert dz.min() <= eps[2] and dz.max() > 0, name
            else:
                assert abs(dz.min()) <= eps[2], (name, "clearance", dz.min())
            contacts += 1
        if job:
            x, y = sites[int(name[-2:]) - 1][:2]
            assert np.all(lo[:2] / K <= [x, y]) and np.all(hi[:2] / K >= [x, y]), name
    # Match the unquantised planting origins to the delivered ground surface.
    m = Model()
    scene.populate(m, date)
    assert len(m.verts) == n
    assert np.all(np.abs(v - np.array(m.verts) * K) <= span / 65535)
    x, y, z = np.array([point for _, _, point in m.sites]).T
    assert np.all(np.abs(ground(x, y) - z) <= eps[2])
    clearance(date, box, parts, v, group, m)
    # Compare projected boxes. The alternative planting and work can coincide by design.
    objects = [
        n
        for n in box
        if n in scene.movable or n.startswith(("litter_", "weed_", "native_"))
    ]
    for j, n in enumerate(objects):
        for q in objects[:j]:
            if q not in scene.movable and n not in scene.movable and n[-2:] == q[-2:]:
                continue
            overlap = np.minimum(box[n][1], box[q][1]) - np.maximum(
                box[n][0], box[q][0]
            )
            assert not np.all(overlap > 0), (n, q, overlap)
    sizes = [p.stat().st_size for p in folder.iterdir() if p.is_file()]
    assert len(tri) <= 200000
    assert sum(sizes) <= 6000000
    print(
        date,
        len(tri),
        "triangles,",
        len(m.sites),
        "sites rooted,",
        contacts,
        "closed objects grounded, no overlapping work or equipment",
    )


def check(folder, scene, ground, sites, clearance):
    for date in ("sim", "dec", "mar", "jul"):
        state(folder, date, scene, ground, sites, clearance)
    for p in folder.iterdir():
        if p.suffix == ".mesh":
            assert p.stat().st_size <= 1000000
        if p.suffix == ".webp":
            assert p.stat().st_size <= 700000
