# ruff: noqa: E501
"""Make the web Simulator's Stretch 3 from Hello Robot's own model in MuJoCo Menagerie
(Apache-2.0): `robot.json` for the physics and `robot.glb` for the view.

    git clone https://github.com/google-deepmind/mujoco_menagerie   # at MENAGERIE
    uv run python scripts/stretch3.py mujoco_menagerie/hello_robot_stretch_3 \\
        ../../apps/web/src/scene/simulator/physics/stretch3

Masses, inertia, joints, limits and gripper linkage are Menagerie's. Changed: parts that never
move against each other are one body, the head and the rubber fingertips' give are fixed; collision meshes are their hulls,
at most HULL points; the robot's parts don't collide with each other; the wheel, lift and arm
motors are retuned (below).
"""

import json
import sys
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
import numpy.typing as npt
import trimesh
from scipy.spatial import ConvexHull

MENAGERIE = "0b8773ab17a2472e819ac366cd9f73d4df352435"
HULL = 32  # points per collision hull
FACES = 32_000  # triangles in the drawn robot, about
ROOT = "base_link"
# The head, and the give of the rubber fingertips: 5 g on two loose hinges, which threw whatever
# was gripped across the room at the 2 ms step the browser runs.
FIXED = {"joint_head_pan", "joint_head_tilt", "joint_head_nav_cam"} | {
    f"rubber_{side}_{axis}" for side in ("left", "right") for axis in "xy"
}
F = npt.NDArray[np.float64]

# Menagerie's wheel motors top out near 0.1 m/s; the robot drives at 0.3 m/s by default. Force
# is held to about 60 N a wheel, our estimate, so it stalls against a wall instead of climbing
# it. Its lift and arm settle several centimetres off target, so they get stiffer position
# control with Menagerie's own force limits. The gripper's pull is held to about 28 N a finger, our
# estimate too; unlimited, it would crush what it holds.
ACTUATORS = (
    '<velocity name="drive_l" joint="joint_left_wheel" kv="8" ctrlrange="-8 8" forcerange="-3 3"/>'
    '<velocity name="drive_r" joint="joint_right_wheel" kv="8" ctrlrange="-8 8" forcerange="-3 3"/>'
    '<position name="lift" joint="joint_lift" kp="4000" kv="250" ctrlrange="0 1.1" forcerange="-70 70"/>'
    '<position name="arm" tendon="extend" kp="2000" kv="120" ctrlrange="0 0.52" forcerange="-56 56"/>'
    '<position name="yaw" joint="joint_wrist_yaw" kp="20" ctrlrange="-1.39 4.42"/>'
    '<position name="pitch" joint="joint_wrist_pitch" kp="50" ctrlrange="-1.57 0.56"/>'
    '<position name="roll" joint="joint_wrist_roll" kp="20" ctrlrange="-3.14 3.14"/>'
    '<position name="grip" joint="joint_gripper_slide" kp="4000" kv="124" ctrlrange="-0.02 0.04" forcerange="-100 100"/>'
)


def num(x: npt.ArrayLike) -> str:
    return " ".join(f"{v:.5g}" for v in np.atleast_1d(np.asarray(x, float)).ravel())


def quat(r: F) -> F:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, r.ravel())
    return q


def thin(points: F, most: int) -> F:
    """The hull's corners, spread out: farthest first."""
    p = points[ConvexHull(points).vertices]
    if len(p) <= most:
        return p
    keep = [int(p[:, 0].argmin())]
    far = np.linalg.norm(p - p[keep[0]], axis=1)
    while len(keep) < most:
        keep.append(int(far.argmax()))
        far = np.minimum(far, np.linalg.norm(p - p[keep[-1]], axis=1))
    return p[keep]


def main(src: Path, out: Path) -> None:
    m = mujoco.MjModel.from_xml_path(str(src / "stretch.xml"))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    name = [m.body(b).name for b in range(m.nbody)]

    def moves(b: int) -> list[int]:
        a = m.body_jntadr[b]
        return [j for j in range(a, a + m.body_jntnum[b]) if m.joint(j).name not in FIXED]

    link = np.zeros(m.nbody, int)  # the body each body is rigidly part of
    for b in range(1, m.nbody):
        link[b] = b if name[b] == ROOT or moves(b) else link[m.body_parentid[b]]
    links = sorted(set(link[1:].tolist()))
    rot = {b: d.xmat[b].reshape(3, 3) for b in links}

    def points(g: int) -> F:
        i = m.geom_dataid[g]
        v = m.mesh_vert[m.mesh_vertadr[i] : m.mesh_vertadr[i] + m.mesh_vertnum[i]]
        world = v @ d.geom_xmat[g].reshape(3, 3).T + d.geom_xpos[g]
        b = link[m.geom_bodyid[g]]
        return np.asarray((world - d.xpos[b]) @ rot[b])

    assets: list[str] = []
    look: dict[tuple[int, tuple[float, ...]], list[trimesh.Trimesh]] = {}
    solid = 'group="3" contype="2" conaffinity="1" mass="0"'

    def geoms(b: int) -> str:
        parts: list[str] = []
        for g in range(m.ngeom):
            if link[m.geom_bodyid[g]] != b:
                continue
            kind = m.geom_type[g]
            if m.geom_group[g] == 2 and kind == mujoco.mjtGeom.mjGEOM_MESH:
                i = m.geom_dataid[g]
                f = m.mesh_face[m.mesh_faceadr[i] : m.mesh_faceadr[i] + m.mesh_facenum[i]]
                rgba = m.mat_rgba[m.geom_matid[g]] if m.geom_matid[g] >= 0 else m.geom_rgba[g]
                mesh = trimesh.Trimesh(points(g), f, process=True)
                look.setdefault((b, tuple(np.round(rgba, 3).tolist())), []).append(mesh)
            if m.geom_group[g] != 3:
                continue
            pos = (d.geom_xpos[g] - d.xpos[b]) @ rot[b]
            if kind == mujoco.mjtGeom.mjGEOM_MESH:
                p = points(g)
                if np.sort(np.ptp(p, axis=0))[0] < 0.002:
                    continue  # a sticker
                assets.append(
                    f'<mesh name="robot_{len(assets)}" vertex="{num(thin(p, HULL).round(4))}"/>'
                )
                parts.append(
                    f'<geom type="mesh" mesh="robot_{len(assets) - 1}" {solid} friction="0.4 .005 .0001"/>'
                )
                continue
            q = quat(rot[b].T @ d.geom_xmat[g].reshape(3, 3))
            shape = {2: "sphere", 5: "cylinder", 6: "box"}[int(kind)]
            grip = (
                'condim="1" priority="1"'
                if shape == "sphere"  # the caster
                else 'condim="6" friction="2 .02 .1" priority="1" solref="0.01 1" solimp="0.99 0.99 0.01"'
                if shape
                == "box"  # the rubber fingertips: twice as stiff as Menagerie's, whose load creeps out in turns
                else 'friction="1 .005 .0001"'
            )
            parts.append(
                f'<geom type="{shape}" size="{num(m.geom_size[g])}" pos="{num(pos)}" quat="{num(q)}" {solid} {grip}/>'
            )
        return "".join(parts)

    def inertial(b: int) -> str:
        own = [c for c in range(1, m.nbody) if link[c] == b and m.body_mass[c] > 0]
        mass = float(m.body_mass[own].sum())
        com = (m.body_mass[own, None] * d.xipos[own]).sum(0) / mass
        total = np.zeros((3, 3))
        for c in own:
            r, off = d.ximat[c].reshape(3, 3), d.xipos[c] - com
            total += r @ np.diag(m.body_inertia[c]) @ r.T
            total += m.body_mass[c] * (off @ off * np.eye(3) - np.outer(off, off))
        i = rot[b].T @ total @ rot[b]
        full = [i[0, 0], i[1, 1], i[2, 2], i[0, 1], i[0, 2], i[1, 2]]
        return f'<inertial pos="{num((com - d.xpos[b]) @ rot[b])}" mass="{mass:.5g}" fullinertia="{num(full)}"/>'

    def joint(j: int) -> str:
        a = m.jnt_dofadr[j]
        kind = "slide" if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_SLIDE else "hinge"
        wheel = "wheel" in m.joint(j).name
        limits = f' range="{num(m.jnt_range[j])}" limited="true"' if m.jnt_limited[j] else ""
        damping, dry = (0.2, 0.05) if wheel else (m.dof_damping[a], m.dof_frictionloss[a])
        stiff = 0 if wheel else m.jnt_stiffness[j]
        return (
            f'<joint name="{m.joint(j).name}" type="{kind}" pos="{num(m.jnt_pos[j])}" axis="{num(m.jnt_axis[j])}"{limits}'
            f' damping="{num(damping)}" frictionloss="{num(dry)}" armature="{num(m.dof_armature[a])}" stiffness="{num(stiff)}"/>'
        )

    def inside(b: int) -> str:
        text = inertial(b) + "".join(joint(j) for j in moves(b) if name[b] != ROOT) + geoms(b)
        if name[b] == "link_SG3_gripper_body":
            c = d.xpos[m.body("link_grasp_center").id]
            text += f'<site name="grasp" pos="{num((c - d.xpos[b]) @ rot[b])}" size="0.005"/>'
        for side in ("left", "right"):
            tip = m.body(f"rubber_tip_{side}").id
            if link[tip] == b:
                pad = d.xpos[tip] + d.xmat[tip].reshape(3, 3) @ [0, 0, 0.01]
                q = quat(rot[b].T @ d.xmat[tip].reshape(3, 3))
                text += f'<site name="pad_{side}" pos="{num((pad - d.xpos[b]) @ rot[b])}" quat="{num(q)}" size="0.005"/>'
        for c in links:
            if c == b or link[m.body_parentid[c]] != b:
                continue
            r = rot[b].T @ rot[c]
            text += (
                f'<body name="{name[c]}" pos="{num((d.xpos[c] - d.xpos[b]) @ rot[b])}" quat="{num(quat(r))}"'
                f' gravcomp="{num(m.body_gravcomp[c])}">{inside(c)}</body>'
            )
        return text

    body = inside(m.body(ROOT).id)
    equal = "".join(
        f'<joint joint1="{m.joint(m.eq_obj1id[e]).name}" joint2="{m.joint(m.eq_obj2id[e]).name}"'
        f' polycoef="{num(m.eq_data[e][:5])}" solref="0.005 1"/>'
        for e in range(m.neq)
    )
    robot: dict[str, Any] = {
        "source": f"mujoco_menagerie@{MENAGERIE[:12]}/hello_robot_stretch_3, Apache-2.0, modified",
        "assets": "".join(assets),
        "body": body,
        "actuators": ACTUATORS,
        "rest": f'<tendon><fixed name="extend">{"".join(f"""<joint joint="joint_arm_l{i}" coef="1"/>""" for i in range(4))}</fixed></tendon>'
        f"<equality>{equal}</equality>",
        "links": [name[b] for b in links if name[b] != ROOT],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "robot.json").write_text(json.dumps(robot, separators=(",", ":")))

    # The view: one node per link and colour, in the scene's axes (Y up).
    total = sum(len(p.faces) for ms in look.values() for p in ms)
    # Small parts keep more of their detail than their triangle count alone would give them.
    weight = sum(len(p.faces) ** 0.75 for ms in look.values() for p in ms)

    def share(p: trimesh.Trimesh) -> float:
        return float(len(p.faces) ** 0.75 / weight)

    scene = trimesh.Scene()
    turn = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    for n, ((b, rgba), ms) in enumerate(look.items()):
        drawn = []
        for p in ms:
            want = max(80, round(FACES * share(p)))
            p.merge_vertices(digits_vertex=5)
            drawn.append(
                p.simplify_quadric_decimation(face_count=want, aggression=9)
                if len(p.faces) > want
                else p
            )
        mesh: Any = trimesh.util.concatenate(drawn)
        mesh.vertices = mesh.vertices @ turn.T
        mesh.visual = trimesh.visual.TextureVisuals(
            material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=[*rgba[:3], 1.0], metallicFactor=0.1, roughnessFactor=0.6
            )
        )
        link_name = "robot" if name[b] == ROOT else name[b]
        scene.add_geometry(mesh, node_name=f"{link_name}.{n}", geom_name=f"{link_name}.{n}")
    (out / "robot.glb").write_bytes(scene.export(file_type="glb", include_normals=False))
    (out / "LICENSE").write_text((src / "LICENSE").read_text())
    sys.stdout.write(f"{total} -> {sum(len(g.faces) for g in scene.geometry.values())} triangles\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
