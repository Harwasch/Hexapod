"""Scan-like room: shell (floor+walls) as one noisy, holey mesh; a table and a box as separate objects.
Tests what a 3D scan needs beyond a heightfield: walls, an overhang you can drive under, a movable object."""
import json
import sys
import time

import coacd
import mujoco
import numpy as np
import trimesh

rng = np.random.default_rng(3)


def scanify(m, edge=0.05, noise=0.006, holes=8):
    m = m.copy()
    v, f = trimesh.remesh.subdivide_to_size(m.vertices, m.faces, edge)
    v = v + rng.normal(0, noise, v.shape)
    c = v[f].mean(1)
    keep = np.ones(len(f), bool)
    for _ in range(holes):
        p = c[rng.integers(len(c))]
        keep &= np.linalg.norm(c - p, axis=1) > rng.uniform(0.08, 0.2)
    return trimesh.Trimesh(v, f[keep], process=False)


def box(ext, at):
    b = trimesh.creation.box(ext)
    b.apply_translation(at)
    return b


shell = trimesh.util.concatenate(
    [box((6, 5, 0.02), (0, 0, -0.01)), box((0.02, 5, 2.5), (3, 0, 1.25)), box((0.02, 5, 2.5), (-3, 0, 1.25)),
     box((6, 0.02, 2.5), (0, 2.5, 1.25)), box((6, 0.02, 2.5), (0, -2.5, 1.25))]
)
table = trimesh.util.concatenate(
    [box((1.4, 0.9, 0.04), (0, 0, 0.73))] + [box((0.05, 0.05, 0.71), (sx * 0.65, sy * 0.4, 0.355)) for sx in (-1, 1) for sy in (-1, 1)]
)
table.apply_translation((0.8, 0, 0))
crate = box((0.4, 0.4, 0.4), (-0.6, 1.2, 0.2))
SHELL, TABLE, CRATE = scanify(shell), scanify(table, 0.03, 0.003, 2), scanify(crate, 0.05, 0.003, 1)


def mesh_xml(name, pts):
    pts = pts + rng.normal(0, 2e-4, pts.shape)
    return f'<mesh name="{name}" vertex="{" ".join(f"{x:.4f}" for x in pts.ravel())}"/>'


def surface_tiles(m, cell=0.25, depth=0.05):
    """Any scanned surface -> convex tiles: points per voxel cell, pushed back along the cell's normal."""
    a, g = [], []
    c = m.triangles_center
    n = m.face_normals
    key = np.floor(c / cell).astype(int)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    t = 0
    for k in range(inv.max() + 1):
        idx = np.flatnonzero(inv.ravel() == k)
        while len(idx):  # split a cell by facing direction so two-sided walls don't cancel out
            seed = n[idx[0]]
            grp = idx[n[idx] @ seed > 0.5]
            idx = idx[n[idx] @ seed <= 0.5]
            nn = n[grp].mean(0)
            nn /= np.linalg.norm(nn) + 1e-9
            tri = m.triangles[grp].reshape(-1, 3)
            if len(grp) < 2:
                continue
            pts = np.concatenate([tri, tri - nn * depth])
            a.append(mesh_xml(f"t{t}", pts))
            g.append(f'<geom type="mesh" mesh="t{t}" rgba=".7 .7 .7 1"/>')
            t += 1
    return a, g


def object_xml(name, m, mode, mass):
    t0 = time.time()
    if mode == "hull":
        parts = [m.vertices]
    else:
        cm = coacd.Mesh(m.vertices, m.faces)
        parts = [np.asarray(p[0]) for p in coacd.run_coacd(cm, threshold=0.05, max_convex_hull=24)]
    a = [mesh_xml(f"{name}{i}", p) for i, p in enumerate(parts)]
    g = [f'<geom type="mesh" mesh="{name}{i}" mass="{mass / len(parts):.3f}"/>' for i in range(len(parts))]
    return a, g, time.time() - t0, len(parts)


def rover(x, y, yaw):
    wh = "".join(
        f'<body pos="{sx * .22} {sy * .27} -.06"><joint name="w{i}" type="hinge" axis="0 1 0" damping=".05"/>'
        f'<geom type="cylinder" size=".12 .04" euler="90 0 0" mass="1.5" friction="1 .01 .001"/></body>'
        for i, (sx, sy) in enumerate([(1, 1), (1, -1), (-1, 1), (-1, -1)])
    )
    body = (f'<body name="rover" pos="{x} {y} .2" euler="0 0 {yaw}"><freejoint/>'
            f'<geom type="box" size=".3 .225 .075" mass="25"/>{wh}</body>')
    acts = "".join(f'<velocity joint="w{i}" kv="20" ctrlrange="-20 20"/>' for i in range(4))
    return body, acts


def run(table_mode, route):
    sa, sg = surface_tiles(SHELL)
    ta, tg, tprep, tparts = object_xml("table", TABLE, table_mode, 20)
    ca, cg, _, _ = object_xml("crate", CRATE, "hull", 5)
    x, y, yaw = route["start"]
    rb, acts = rover(x, y, yaw)
    xml = (f'<mujoco><option timestep="0.002" integrator="implicitfast"/><asset>{"".join(sa + ta + ca)}</asset>'
           f'<worldbody>{"".join(sg)}<body name="table"><freejoint/>{"".join(tg)}</body>'
           f'<body name="crate"><freejoint/>{"".join(cg)}</body>{rb}</worldbody><actuator>{acts}</actuator></mujoco>')
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    r, cr, tb = m.body("rover").id, m.body("crate").id, m.body("table").id
    mujoco.mj_forward(m, d)
    c0, t0p = d.xipos[cr].copy(), d.xipos[tb].copy()
    secs, wall0 = route["secs"], time.time()
    for i in range(int(secs / 0.002)):
        d.ctrl[:] = 1 / 0.12 if i * 0.002 > 0.5 else 0
        mujoco.mj_step(m, d)
    wall = time.time() - wall0
    p = d.xpos[r]
    return dict(table=table_mode, route=route["name"], table_parts=tparts, coacd_s=round(tprep, 1),
                geoms=int(m.ngeom), realtime_x=round(secs / wall, 1), rover_end=[round(v, 2) for v in p],
                crate_moved_m=round(float(np.linalg.norm(d.xipos[cr][:2] - c0[:2])), 2),
                table_moved_m=round(float(np.linalg.norm(d.xipos[tb][:2] - t0p[:2])), 2))


ROUTES = [
    dict(name="under table", start=(-1.5, 0, 0), secs=5),   # drive +x under the table top
    dict(name="push crate", start=(-0.6, -0.3, 90), secs=4),  # drive +y into the crate
    dict(name="into wall", start=(1.5, 1.6, 0), secs=4),      # drive +x into the wall at x=3
]
if __name__ == "__main__":
    print("shell tris", len(SHELL.faces), "table tris", len(TABLE.faces), flush=True)
    for mode in sys.argv[1:] or ["hull", "coacd"]:
        for rt in ROUTES:
            print(json.dumps(run(mode, rt)), flush=True)
