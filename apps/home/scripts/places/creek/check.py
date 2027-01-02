"""Validate the shipped quantised streams, including when another bake changes the bounding box."""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from fieldwork import SITES
from geometry import K, Model
from plants import plant
from valley import WATER, ground, terrain

MOVABLE = ["barrow", "pail", "log", "flat", "basket"]


def check(folder, date):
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
        movable = name in MOVABLE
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
            x, y = SITES[int(name[-2:]) - 1]
            assert np.all(lo[:2] / K <= [x, y]) and np.all(hi[:2] / K >= [x, y]), name
    # Match the unquantised planting origins to the delivered ground surface.
    m = Model()
    terrain(m)
    plant(m, date)
    assert len(m.verts) == n
    assert np.all(np.abs(v - np.array(m.verts) * K) <= span / 65535)
    x, y, z = np.array([point for _, _, point in m.sites]).T
    assert np.all(np.abs(ground(x, y) - z) <= eps[2])
    # The two people follow this strip of flat ground and kneel by the guard.
    if date in ("jul", "dec"):
        u, w = np.mgrid[6.44:11.36:0.04, 1.59:2.13:0.04]
        assert not ground(u, w).any()
        for n, (a, b) in box.items():
            if n in MOVABLE and n != "barrow":
                assert b[0] < 6.4 or a[0] > 11.44 or a[1] > 2.13 or b[1] < 1.59, n
        # The empty end of the wheelbarrow handles projects beyond the feet.
        # Check the actual rails and legs at foot height in the walking lane.
        cart = next(p for p in parts if p["name"] == "barrow")
        q = v[np.unique(group(cart))] / K
        # Maximum turning reach from the carrier's last mark, in metres.
        toe = 11.07 + np.hypot(0.202, 0.162 + 0.061 + 0.202 * np.sin(0.132))
        assert not np.any(
            (q[:, 0] < toe) & (q[:, 1] > 1.59) & (q[:, 1] < 2.13) & (q[:, 2] < 0.18)
        )
        for n, kind, (x, y, z) in m.sites:
            if kind in ("tube", "willow", "mulefat", "cotton"):
                assert x < 6.3 or x > 11.6 or y < 1.42 or y > 2.3, (n, kind, x, y)
    if date == "dec":
        for sign in (-1, 1):
            # Rotate both feet by the wader's heading, with the body raised
            # 5 cm above its local origin and the feet 27 cm below that origin.
            a = 0.15
            floor = ground(
                7.45 + sign * (0.027 * np.cos(a) - 0.056 * np.sin(a)),
                4.42 + sign * (0.027 * np.sin(a) + 0.056 * np.cos(a)),
            )
            assert WATER - 0.22 <= floor < WATER
    # Compare projected boxes. The alternative planting and work can coincide by design.
    objects = [
        n for n in box if n in MOVABLE or n.startswith(("litter_", "weed_", "native_"))
    ]
    for j, n in enumerate(objects):
        for q in objects[:j]:
            if q not in MOVABLE and n not in MOVABLE and n[-2:] == q[-2:]:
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


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    for date in ("sim", "dec", "mar", "jul"):
        check(folder, date)
    for p in folder.iterdir():
        if p.suffix == ".mesh":
            assert p.stat().st_size <= 1000000
        if p.suffix == ".webp":
            assert p.stat().st_size <= 700000
