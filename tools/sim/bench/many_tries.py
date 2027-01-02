"""How long do 1,000 tries of one robot job take on plain processors?

The synthetic scan-like room, the floor cleaner of the web Simulator, one fixed route through an
80 cm doorway. Every try starts a little differently: where the robot stands, where the crate was
left, how slippery the floor is and how evenly its wheels pull.

    uv run python bench/many_tries.py 1000
"""

import json
import math
import sys
import time
from multiprocessing import Pool, cpu_count
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1]))
from worldops_sim.scene import to_mjcf  # noqa: E402

ROOM = Path(__file__).parents[3] / "apps/web/src/scene/simulator/physics/fixtures/room.json"
WAY = [(-2.0, -1.5), (-0.5, -0.55), (1.0, -0.55), (1.0, 0.6), (-0.6, 1.3), (-2.3, 1.9)]
R, HALF, V = 0.035, 0.1175, 0.35
MODEL = None


def xml(crate, mu):
    m = json.loads(ROOM.read_text())
    x = to_mjcf(m, offsets={"crate-1": [crate[0], 0, -crate[1], 0, 0, 0, 1]})
    wheel = "".join(
        f'<body name="w{s}" pos="0 {y} {R}"><joint name="w{s}" type="hinge" axis="0 1 0" damping="0.01"/>'
        f'<geom type="cylinder" size="{R} 0.01" quat="0.7071068 0.7071068 0 0" mass="0.2" friction="{1.2 * mu} .005 .0001"/></body>'
        for s, y in (("l", HALF), ("r", -HALF))
    )
    body = (
        f'<body name="robot" pos="{WAY[0][0]} {WAY[0][1]} 0.003"><freejoint name="robot"/>'
        '<geom name="shell" type="cylinder" size="0.17 0.04" pos="0 0 0.052" mass="3.0" friction="0.3 .005 .0001"/>'
        + wheel
        + "".join(
            f'<geom type="sphere" size="0.012" pos="{x_} 0 0.015" mass="0.05" friction="0.02 .005 .0001"/>'
            for x_ in (0.12, -0.12)
        )
        + "</body>"
    )
    act = (
        "<actuator>"
        + "".join(
            f'<velocity joint="w{s}" kv="1.5" ctrlrange="-14 14" forcerange="-0.6 0.6"/>'
            for s in "lr"
        )
        + "</actuator>"
    )
    return x.replace("</worldbody>", body + "</worldbody>" + act)


def one(seed):
    g = np.random.default_rng(seed)
    m = mujoco.MjModel.from_xml_string(xml(g.uniform(-0.9, 0.9, 2), g.uniform(0.4, 1.1)))
    d = mujoco.MjData(m)
    q = m.joint("robot").qposadr[0]
    yaw = g.normal(0.5, 0.25)
    d.qpos[q : q + 2] += g.normal(0, 0.06, 2)
    d.qpos[q + 3 : q + 7] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
    pull = g.normal(1, 0.04, 2)
    shell = m.geom("shell").id
    i, bump = 1, False
    every = max(1, round(0.02 / m.opt.timestep))
    t0 = time.perf_counter()
    while d.time < 60:
        x, y = d.qpos[q], d.qpos[q + 1]
        w, _, _, z = d.qpos[q + 3 : q + 7]
        h = 2 * math.atan2(z, w)
        if math.hypot(WAY[i][0] - x, WAY[i][1] - y) < 0.15:
            i += 1
            if i == len(WAY):
                break
        e = (math.atan2(WAY[i][1] - y, WAY[i][0] - x) - h + math.pi) % (2 * math.pi) - math.pi
        v, o = V * max(0, 1 - abs(e) * 1.3), max(-2.0, min(2.0, 3 * e))
        d.ctrl[:] = np.array([v - o * HALF, v + o * HALF]) / R * pull
        mujoco.mj_step(m, d, every)
        for c in d.contact[: d.ncon]:
            # the shell is never near the floor: whatever it touches is something in the way
            if c.dist < 0 and shell in (c.geom1, c.geom2):
                bump = True
        if bump:
            break
    return i == len(WAY) and not bump, d.time, time.perf_counter() - t0


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    t = time.perf_counter()
    with Pool() as p:
        out = np.array(p.map(one, range(n), chunksize=8))
    took = time.perf_counter() - t
    print(f"{n} tries, {cpu_count()} cores, {took:.1f} s")
    print(f"clean arrivals {out[:, 0].mean():.1%}, robot time {out[:, 1].sum() / 3600:.2f} h")
    print(
        f"core seconds a try {took * cpu_count() / n:.2f}, speed per core {out[:, 1].sum() / out[:, 2].sum():.0f}x"
    )
