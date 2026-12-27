"""Open G1 walking skill (mjswan locomotion.onnx, Apache-2.0) on a scan-like floor in MuJoCo 4.2.
Course: 1 cm noisy floor from a scan (heightfield), a 2 cm rug edge, an 80 cm doorway, then a full turn.
Run empty and carrying 1.5 kg held in front. Usage: g1_walk.py TRIES LOAD_KG [flat]"""
import json
import sys
import time

import mujoco
import numpy as np
import onnxruntime as ort

G1 = "/home/user/g1dl/scenes/unitree_g1/g1.xml"
CFG = json.load(open("/home/user/g1dl/policies/locomotion.json"))
POL = ort.InferenceSession("/home/user/g1dl/policies/locomotion.onnx")
names, q0 = CFG["policy_joint_names"], np.array(CFG["default_joint_pos"])
act = CFG["actions"]["joint_pos"]
scale = np.array([act["scale"][n] for n in names])
kp = np.array([act["stiffness"][n] for n in names])
kd = np.array([act["damping"][n] for n in names])


def floor_xml(seed, flat):
    if flat:
        return "", '<geom name="floor" type="plane" size="0 0 .05" friction="1 .005 .0001" condim="3"/>'
    rng = np.random.default_rng(seed)
    n, half = 321, 8.0  # 5 cm grid over 16 m, like the converter's heightfield
    z = rng.normal(0, 0.005, (n, n))  # +-1 cm scan noise (2 sigma)
    z = (z + np.roll(z, 1, 0) + np.roll(z, 1, 1)) / 3  # LiDAR floors are smooth-noisy, not white noise
    lo, hi = z.min(), z.max()
    e = (z - lo) / (hi - lo)
    a = (f'<hfield name="hf" nrow="{n}" ncol="{n}" size="{half} {half} {hi - lo:.4f} .2" '
         f'elevation="{" ".join(f"{v:.4f}" for v in e.ravel())}"/>')
    g = (f'<geom name="floor" type="hfield" hfield="hf" pos="0 0 {lo:.4f}" friction="1 .005 .0001" condim="3"/>'
         # 2 cm rug from x=1.5 to 3.0 (edge on, edge off), softer friction
         '<geom name="rug" type="box" size=".75 .8 .01" pos="2.25 0 .01" friction=".8 .005 .0001" rgba=".6 .2 .2 1"/>'
         # doorway at x=4: 80 cm gap, 12 cm thick walls
         '<geom name="wall_l" type="box" size=".06 1.5 1.1" pos="4 1.9 1.1" rgba=".8 .8 .8 1"/>'
         '<geom name="wall_r" type="box" size=".06 1.5 1.1" pos="4 -1.9 1.1" rgba=".8 .8 .8 1"/>')
    return a, g


def model(seed, load, flat):
    a, g = floor_xml(seed, flat)
    path = f"/home/user/g1dl/scenes/unitree_g1/_course_{seed}.xml"
    open(path, "w").write(f'<mujoco><include file="g1.xml"/><asset>{a}</asset><worldbody>{g}</worldbody></mujoco>')
    spec = mujoco.MjSpec.from_file(path)
    if load > 0:  # basket held in front of the chest, both arms closed: a rigid mass, no fingers
        b = spec.body("torso_link").add_body(name="basket", pos=[0.32, 0, 0.12])
        b.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=[0.12, 0.17, 0.08], mass=load, contype=0, conaffinity=0)
    return spec.compile()


def run(seed, load, flat, log=False):
    m = model(seed, load, flat)
    d = mujoco.MjData(m)
    jid = [m.joint(n).id for n in names]
    qa = np.array([m.jnt_qposadr[j] for j in jid])
    va = np.array([m.jnt_dofadr[j] for j in jid])
    aid = np.array([m.actuator(n).id for n in names])
    rng = np.random.default_rng(seed + 1000)
    d.qpos[2] = 0.80
    d.qpos[1] = rng.uniform(-0.1, 0.1)
    yaw0 = rng.uniform(-0.1, 0.1)
    d.qpos[3:7] = [np.cos(yaw0 / 2), 0, 0, np.sin(yaw0 / 2)]
    d.qpos[qa] = q0
    mujoco.mj_forward(m, d)
    pel = m.body("pelvis").id
    walls = {m.geom("wall_l").id, m.geom("wall_r").id} if not flat else set()
    last = np.zeros(29, np.float32)
    phase, turned, t_turn, yaw_prev = "walk", 0.0, None, None
    bump = fall = False
    for k in range(int(30 / 0.02)):  # 30 s budget
        x, y = d.qpos[0], d.qpos[1]
        R = d.xmat[pel].reshape(3, 3)
        yaw = np.arctan2(R[1, 0], R[0, 0])
        if phase == "walk":
            cmd = [0.6, np.clip(-1.0 * y, -0.3, 0.3), np.clip(-1.5 * yaw, -0.6, 0.6)]
            if x > 5.0:
                phase, yaw_prev = "turn", yaw
        elif phase == "turn":
            cmd = [0.0, 0.0, 1.0]
            turned += (yaw - yaw_prev + np.pi) % (2 * np.pi) - np.pi
            yaw_prev = yaw
            if turned >= 2 * np.pi:
                phase, t_turn = "done", d.time
        if phase == "done" and d.time - t_turn > 1.0:
            break
        vel = np.zeros(6)
        mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_BODY, pel, vel, 1)  # local frame: ang, lin
        obs = np.concatenate([vel[3:], vel[:3], R.T @ [0, 0, -1], d.qpos[qa] - q0, d.qvel[va], last, cmd]).astype(np.float32)
        a = POL.run(None, {"observation": obs[None]})[0][0]
        last = a.astype(np.float32)
        target = q0 + scale * a
        for _ in range(4):
            d.ctrl[aid] = kp * (target - d.qpos[qa]) - kd * d.qvel[va]
            mujoco.mj_step(m, d)
        if d.xpos[pel][2] < 0.45:
            fall = True
            break
        for c in d.contact[: d.ncon]:
            if c.geom1 in walls or c.geom2 in walls:
                bump = True
    ok = phase == "done" and not fall and not bump
    return dict(seed=seed, ok=bool(ok), fall=bool(fall), bump=bool(bump), phase=phase, x=round(float(d.qpos[0]), 2), t=round(d.time, 1))


if __name__ == "__main__":
    tries, load = int(sys.argv[1]), float(sys.argv[2])
    flat = len(sys.argv) > 3 and sys.argv[3] == "flat"
    t0, res = time.time(), []
    for s in range(tries):
        r = run(s, load, flat)
        res.append(r)
        if not r["ok"]:
            print(json.dumps(r), flush=True)
    sim = sum(r["t"] for r in res)
    print(json.dumps(dict(load_kg=load, floor="flat" if flat else "scan", ok=sum(r["ok"] for r in res), of=tries,
                          falls=sum(r["fall"] for r in res), bumps=sum(r["bump"] for r in res),
                          realtime_x=round(sim / (time.time() - t0), 1))))
