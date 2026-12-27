"""MuJoCo 4.2: rover on a scan-like mesh, three ways to turn the mesh into collision geometry."""
import json
import os
import sys
import time

import mujoco
import numpy as np
from scipy.interpolate import griddata, RegularGridInterpolator

d = np.load("terrain.npz")
V, F = d["V"], d["F"]
used = np.unique(F)
P = V[used]
truth = RegularGridInterpolator(
    (np.linspace(-8, 8, 201), np.linspace(-8, 8, 201)), V[:, 2].reshape(201, 201).T
)

ROVER = """
<body name="rover" pos="{x} {y} {z}" euler="0 0 {yaw}">
  <freejoint/>
  <geom type="box" size=".3 .225 .075" mass="25" rgba=".9 .4 .2 1"/>
  {wheels}
</body>"""
WHEEL = """<body pos="{x} {y} -.06"><joint name="w{i}" type="hinge" axis="0 1 0" damping=".05"/>
  <geom type="cylinder" size=".12 .04" euler="90 0 0" mass="1.5" friction="1.0 .01 .001" rgba=".1 .1 .1 1"/></body>"""


def rover_xml(x, y, z, yaw=0):
    wh = "".join(
        WHEEL.format(x=sx * 0.22, y=sy * 0.27, i=i)
        for i, (sx, sy) in enumerate([(1, 1), (1, -1), (-1, 1), (-1, -1)])
    )
    acts = "".join(f'<velocity joint="w{i}" kv="20" ctrlrange="-20 20"/>' for i in range(4))
    return ROVER.format(x=x, y=y, z=z, yaw=yaw, wheels=wh), acts


def env_hfield(res=0.04):
    n = int(16 / res) + 1
    g = np.linspace(-8, 8, n)
    GX, GY = np.meshgrid(g, g, indexing="xy")
    Z = griddata(P[:, :2], P[:, 2], (GX, GY), method="linear")
    hole = np.isnan(Z)
    if hole.any():
        Z[hole] = griddata(P[:, :2], P[:, 2], (GX[hole], GY[hole]), method="nearest")
    lo, hi = Z.min(), Z.max()
    elev = ((Z - lo) / (hi - lo)).astype(np.float32)
    xml = f'<hfield name="hf" nrow="{n}" ncol="{n}" size="8 8 {hi - lo:.4f} 0.3"/>'
    geom = f'<geom type="hfield" hfield="hf" pos="0 0 {lo:.4f}" friction="1 .01 .001"/>'
    return xml, geom, elev


def env_patches(cell=0.25, depth=0.3):
    assets, geoms = [], []
    cx = np.floor((P[:, 0] + 8) / cell).astype(int)
    cy = np.floor((P[:, 1] + 8) / cell).astype(int)
    key = cx * 1000 + cy
    order = np.argsort(key)
    ks, starts = np.unique(key[order], return_index=True)
    bounds = list(starts[1:]) + [len(order)]
    for k, s, e in zip(ks, starts, bounds):
        pts = P[order[s:e]]
        if len(pts) < 3:
            continue
        both = np.concatenate([pts, pts - [0, 0, depth]])
        both = both + np.random.default_rng(int(k)).normal(0, 2e-4, both.shape)
        name = f"p{k}"
        assets.append(
            f'<mesh name="{name}" vertex="{" ".join(f"{v:.4f}" for v in both.ravel())}"/>'
        )
        geoms.append(f'<geom type="mesh" mesh="{name}" friction="1 .01 .001"/>')
    return "".join(assets), "".join(geoms)


def env_naive():
    verts = " ".join(f"{v:.4f}" for v in P.ravel())
    return f'<mesh name="scan" vertex="{verts}"/>', '<geom type="mesh" mesh="scan"/>'


def build(kind, start, yaw=0):
    t0 = time.time()
    elev = None
    if kind == "hfield":
        a, g, elev = env_hfield()
    elif kind == "patches":
        a, g = env_patches()
    else:
        a, g = env_naive()
    x, y = start
    z0 = float(truth([[x, y]])[0]) + 0.25
    body, acts = rover_xml(x, y, z0, yaw)
    xml = f"""<mujoco><option timestep="0.002" integrator="implicitfast"/>
<asset>{a}</asset><worldbody>{g}{body}</worldbody><actuator>{acts}</actuator></mujoco>"""
    m = mujoco.MjModel.from_xml_string(xml)
    if elev is not None:
        m.hfield_data[:] = elev.ravel()
    return m, time.time() - t0


def run(kind, start, speed, secs, yaw=0):
    m, prep = build(kind, start, yaw)
    dat = mujoco.MjData(m)
    rid = m.body("rover").id
    zs, tilt, clear = [], 0.0, 1e9
    steps = int(secs / m.opt.timestep)
    t0 = time.time()
    for i in range(steps):
        dat.ctrl[:] = speed / 0.12 if i * m.opt.timestep > 1.0 else 0
        mujoco.mj_step(m, dat)
        if i % 10 == 0:
            p = dat.xpos[rid]
            ground = float(truth([np.clip(p[:2], -7.99, 7.99)])[0])
            clear = min(clear, p[2] - ground)
            up = dat.xmat[rid].reshape(3, 3)[:, 2]
            tilt = max(tilt, np.degrees(np.arccos(np.clip(up[2], -1, 1))))
            zs.append(p[2])
    wall = time.time() - t0
    p = dat.xpos[rid]
    rest = np.array(zs[: int(0.9 / (10 * m.opt.timestep))])
    return dict(
        env=kind,
        prep_s=round(prep, 2),
        realtime_x=round(secs / wall, 1),
        moved_m=round(float(np.hypot(p[0] - start[0], p[1] - start[1])), 2),
        min_clearance_cm=round(clear * 100, 1),
        max_tilt_deg=round(tilt, 1),
        rest_jitter_mm=round(float(np.std(np.diff(rest[len(rest) // 2 :]))) * 1000, 2),
        geoms=int(m.ngeom),
    )


if __name__ == "__main__":
    out = []
    for kind in sys.argv[1:] or ["hfield", "patches", "naive"]:
        for route, start, speed, yaw in [("ramp 20deg", (-2.5, -3), 1.0, 0), ("curb 6cm", (0, 0.5), 1.0, 90)]:
            r = run(kind, start, speed, 7.0, yaw)
            r["route"] = route
            print(json.dumps(r), flush=True)
            out.append(r)
    json.dump(out, open(f"mj_{os.getpid()}.json", "w"))
