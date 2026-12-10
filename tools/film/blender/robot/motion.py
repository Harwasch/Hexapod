"""Per-frame motion from the film timeline: body, planted feet, swing arcs, arm and mast.

Inputs are tools/film/timeline/out/{timeline,world}.json (Blender coordinates, fps 24).
- Body: the timeline's body pose (the engine's levelling, bob, sway and pull lean), lowered
  only if a planted foot would be out of reach.
- Feet: every stance (one `hold`) is a single foothold, snapped onto the terrain with this
  robot's pad radius and held constant, so a planted foot cannot slide. Swing arcs between
  footholds are this robot's own: higher than the engine's, to clear the grass.
- Arm: the engine's pull choreography (reach, grip, strain, the root giving, lift, swing to
  the bin round the left side, release) solved with this arm's IK, through joint springs
  for overshoot and settle.
If a frame has no feet, the feet are solved here with a tripod gait over the root path.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from mathutils import Matrix, Quaternion, Vector

from . import kinematics as K
from . import spec

# Pull phase marks (fractions of a pull), as rover.ts and timeline.json `robot.pullPhases`.
P = {"lean": 0.16, "hover": 0.19, "grip": 0.3, "closed": 0.36, "strain": 0.47, "lifted": 0.53,
     "up": 0.6, "bin": 0.78, "release": 0.8, "open": 0.85, "back": 0.86}

# Arm waypoints, (yaw, radius, height) of the grasp point about the yaw pivot (body axes).
# Ready: folded flat, forearm beside the upper arm (elevation and bend both 177 degrees), the
# gripper hanging just ahead of the nose.
REST = (0.0, spec.L2 + spec.L1 * math.cos(math.radians(177)),
        spec.SHOULDER_UP + spec.L1 * math.sin(math.radians(177)) - spec.GRASP)
BIN_WAY = (math.pi, spec.TURRET_X - spec.BIN_X,
           spec.DECK + spec.BIN_H + 0.12 + spec.GRASP_HEIGHT - spec.YAW_Z)

SWING_MIN, SWING_MAX = 0.07, 0.11  # swing apex above the straight line between footholds
JUMP = 0.3  # a root move this large between frames is a cut in sim time (no swing arc)


# ---------------------------------------------------------------------------------------------
# Terrain


class Terrain:
    """Bilinear heights from world.json's grids, finest grid that covers the point."""

    def __init__(self, world: dict | None, fn=None) -> None:
        """`fn(x, y)` is the height where no grid covers the point (default: 0)."""
        self.grids = []
        self.fn = fn
        if world:
            for g in world["terrain"]["grids"]:
                self.grids.append(g)
            self.grids.sort(key=lambda g: g["spacing"])

    def height(self, x: float, y: float) -> float:
        for g in self.grids:
            s = g["spacing"]
            fx, fy = (x - g["x0"]) / s, (y - g["y0"]) / s
            i, j = math.floor(fx), math.floor(fy)
            if 0 <= i < g["nx"] - 1 and 0 <= j < g["ny"] - 1:
                u, v = fx - i, fy - j
                h, nx = g["heights"], g["nx"]
                a = h[j * nx + i]
                b = h[j * nx + i + 1]
                c = h[(j + 1) * nx + i]
                d = h[(j + 1) * nx + i + 1]
                return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v
        return self.fn(x, y) if self.fn else 0.0

    def normal(self, x: float, y: float, e: float = 0.15) -> Vector:
        gx = (self.height(x + e, y) - self.height(x - e, y)) / (2 * e)
        gy = (self.height(x, y + e) - self.height(x, y - e)) / (2 * e)
        return Vector((-gx, -gy, 1.0)).normalized()


# ---------------------------------------------------------------------------------------------
# Output


@dataclass
class Pose:
    frame: int
    root: Vector
    heading: float
    body: Matrix  # body world matrix
    ankles: list[Vector]
    normals: list[Vector]
    planted: list[bool]
    holds: list[int]
    arm: K.ArmPose
    grip: float
    pan: float
    tilt: float
    pull: dict | None = None
    pulled: int = 0
    reach_ok: list[bool] = field(default_factory=list)


def load(path: str | None) -> dict | None:
    if not path:
        return None
    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------------------------------------
# Feet


def _snap(terrain: Terrain, p) -> Vector:
    return Vector((p[0], p[1], terrain.height(p[0], p[1]) + spec.FOOT_R))


def solve_feet(frames: list[dict], terrain: Terrain) -> tuple[list, list, list]:
    """Ankles, pad normals and planted flags per frame and foot."""
    n = len(frames)
    roots = [Vector(fr["robot"]["root"]) for fr in frames]
    cont = [False] + [(roots[f] - roots[f - 1]).length < JUMP for f in range(1, n)]
    ankles = [[None] * 6 for _ in range(n)]
    normals = [[None] * 6 for _ in range(n)]
    planted = [[False] * 6 for _ in range(n)]
    for k in range(6):
        feet = [fr["robot"]["feet"][k] for fr in frames]
        # Stance runs: consecutive planted frames on one hold, joined by continuous frames.
        runs = []  # (first, last, foothold)
        f = 0
        while f < n:
            if feet[f]["planted"]:
                g = f
                while (g + 1 < n and feet[g + 1]["planted"] and feet[g + 1]["hold"] == feet[f]["hold"]
                       and cont[g + 1]):
                    g += 1
                runs.append((f, g, _snap(terrain, feet[f]["pos"])))
                f = g + 1
            else:
                f += 1
        run_at = [None] * n
        for r in runs:
            for f in range(r[0], r[1] + 1):
                run_at[f] = r
        prev = None
        for f in range(n):
            r = run_at[f]
            if r is not None:
                ankles[f][k] = r[2].copy()
                normals[f][k] = terrain.normal(r[2].x, r[2].y)
                planted[f][k] = True
                prev = r
                continue
            nxt = next((q for q in runs if q[0] > f), None)
            linked = (prev is not None and nxt is not None
                      and all(cont[g] for g in range(prev[1] + 1, nxt[0] + 1)))
            if linked:
                ankles[f][k], normals[f][k] = _swing(prev, nxt, f, terrain)
            else:
                p = feet[f]["pos"]
                ground = terrain.height(p[0], p[1])
                lift = max(0.0, p[2] - ground - 0.016)
                ankles[f][k] = Vector((p[0], p[1], ground + spec.FOOT_R + lift))
                normals[f][k] = terrain.normal(p[0], p[1])
    return ankles, normals, planted


def swing_point(p0: Vector, p1: Vector, u: float, terrain: Terrain) -> Vector:
    """Ankle on the swing arc from foothold p0 to p1 at u in (0, 1): lift off nearly
    straight up, travel high, set down nearly straight down."""
    s = K.min_jerk((u - 0.1) / 0.8)
    x = p0.x + (p1.x - p0.x) * s
    y = p0.y + (p1.y - p0.y) * s
    base = p0.z + (p1.z - p0.z) * s
    step = math.hypot(p1.x - p0.x, p1.y - p0.y)
    apex = K.clamp(0.05 + 0.25 * step, SWING_MIN, SWING_MAX)
    lift = apex * math.sin(math.pi * K.clamp(u)) ** 0.7
    ground = terrain.height(x, y) + spec.FOOT_R
    return Vector((x, y, max(base, ground) + lift))


def _swing(prev, nxt, f: int, terrain: Terrain):
    a, b = prev[1], nxt[0]
    u = (f - a) / (b - a)
    p = swing_point(prev[2], nxt[2], u, terrain)
    n0 = terrain.normal(prev[2].x, prev[2].y)
    n1 = terrain.normal(nxt[2].x, nxt[2].y)
    s = K.min_jerk(u)
    return p, (n0 * (1 - s) + n1 * s).normalized()


# ---------------------------------------------------------------------------------------------
# Body


def body_matrix(fr: dict) -> Matrix:
    b = fr["robot"]["body"]
    q = Quaternion(b["quat"])
    return Matrix.Translation(Vector(b["pos"])) @ q.to_matrix().to_4x4()


def lower_into_reach(body: Matrix, ankles, planted) -> tuple[Matrix, float]:
    """Drop the body along world z until every planted foot is within reach."""
    drop = 0.0
    for _ in range(3):
        inv = body.inverted()
        worst = 0.0
        for i in range(6):
            if not planted[i]:
                continue
            p = inv @ ankles[i]
            hx, hy, hz = spec.HIPS[i]
            rho = math.hypot(p.x - hx, p.y - hy) - spec.COXA
            if rho >= spec.REACH:
                continue
            v = math.sqrt(spec.REACH**2 - rho * rho)
            worst = max(worst, -(p.z - hz) - v)
        if worst <= 1e-6:
            break
        body = Matrix.Translation((0, 0, -worst - 1e-4)) @ body
        drop += worst
    return body, drop


# ---------------------------------------------------------------------------------------------
# Arm


def _cyl(p: Vector) -> tuple[float, float, float]:
    """(yaw, radial in the arm plane, height) of a point about the yaw pivot."""
    return K.plane_yaw(p.x, p.y), K.plane_radial(p.x, p.y), p.z


def _arc(a, b, u, rise, down):
    yaw = K.lerp(a[0], b[0], u)
    r = K.lerp(a[1], b[1], u)
    h = K.lerp(a[2], b[2], u) + rise * math.sin(math.pi * u)
    return K.arm_ik((r * math.cos(yaw), r * math.sin(yaw), h), down, yaw)


def arm_target(phase: float | None, local: Vector | None, down) -> tuple[K.ArmPose, float]:
    """Arm pose and grip (0 open .. 1 closed) for a pull phase; `local` is the plant's
    grasp point relative to the yaw pivot (body axes)."""
    if phase is None or local is None:
        return _arc(REST, REST, 0, 0, down), 0.15
    hover = _cyl(local)
    hover = (hover[0], hover[1], hover[2] + 0.22)
    by = hover[0] if abs(hover[0]) > math.pi / 2 else math.pi
    bin_way = (by, BIN_WAY[1], BIN_WAY[2])
    if phase < P["hover"]:
        pose = _arc(REST, hover, K.ease((phase - 0.02) / (P["hover"] - 0.02)), 0.06, down)
    elif phase < P["grip"]:
        u = K.ease((phase - P["hover"]) / (P["grip"] - P["hover"]))
        pose = K.arm_ik((local.x, local.y, local.z + 0.22 * (1 - u)), down, hover[0])
    elif phase < P["strain"]:
        # Holding on: a centimetre of stretch as the strain builds, the root not giving yet.
        u = K.smooth(P["closed"], P["strain"], phase)
        pose = K.arm_ik((local.x, local.y, local.z + 0.008 * u), down, hover[0])
    elif phase < P["up"]:
        # It gives: out of the ground fast, slowing as the roots clear.
        u = 1 - (1 - K.clamp((phase - P["strain"]) / (P["up"] - P["strain"]))) ** 2.4
        pose = K.arm_ik((local.x, local.y, local.z + 0.008 + 0.292 * u), down, hover[0])
    elif phase < P["bin"]:
        lifted = (hover[0], hover[1], local.z + 0.3)
        pose = _arc(lifted, bin_way, K.ease((phase - P["up"]) / (P["bin"] - P["up"])), 0.08, down)
    elif phase < P["back"]:
        pose = _arc(bin_way, bin_way, 0, 0, down)
    else:
        pose = _arc(bin_way, REST, K.ease((phase - P["back"]) / (1 - P["back"])), 0.08, down)
    closing = K.smooth(P["grip"], P["closed"] - 0.01, phase)
    opening = K.smooth(P["release"], P["open"], phase)
    if phase < P["grip"]:
        grip = K.lerp(0.15, 0.0, K.smooth(0, P["hover"], phase))
    else:
        grip = closing * (1 - opening)
    return pose, grip


# ---------------------------------------------------------------------------------------------


def solve(timeline: dict, world: dict | None, terrain: Terrain | None = None,
          frames: range | None = None) -> list[Pose]:
    terrain = terrain or Terrain(world)
    all_frames = timeline["frames"]
    idx = list(frames) if frames is not None else list(range(len(all_frames)))
    frs = [all_frames[f] for f in idx]
    if any("feet" not in fr["robot"] for fr in frs):
        from .gait import synth_feet

        synth_feet(frs, terrain)
    ankles, normals, planted = solve_feet(frs, terrain)
    broom = {b["id"]: b for b in (world or {}).get("broom", [])}
    js = {"yaw": K.Spring(13, 0.82), "elevation": K.Spring(13, 0.72),
          "bend": K.Spring(15, 0.7), "grip": K.Spring(24, 0.9)}
    head = {"pan": K.Spring(6, 0.8), "tilt": K.Spring(6, 0.8)}
    out: list[Pose] = []
    prev_t, prev_root, heading_prev = None, None, None
    for n, fr in enumerate(frs):
        r = fr["robot"]
        root = Vector(r["root"])
        heading = r["heading"]
        if heading_prev is not None:
            while heading - heading_prev > math.pi:
                heading -= 2 * math.pi
            while heading - heading_prev < -math.pi:
                heading += 2 * math.pi
        heading_prev = heading
        body, _ = lower_into_reach(body_matrix(fr), ankles[n], planted[n])
        t = fr.get("t", n / 24)
        jump = (prev_t is None or abs(t - prev_t) > 0.25
                or (root - prev_root).length > JUMP)
        dt = 0.0 if jump else max(0.0, t - prev_t)
        prev_t, prev_root = t, root
        # Arm and mast targets.
        rot = body.to_3x3().normalized()
        down = tuple(rot.inverted() @ Vector((0, 0, -1)))
        pull = r.get("pull")
        local = None
        phase = None
        plant_local = None
        if pull is not None and pull["plant"] in broom:
            pos = Vector(broom[pull["plant"]]["pos"])
            grasp_w = pos + Vector((0, 0, spec.GRASP_HEIGHT))
            plant_local = body.inverted() @ grasp_w
            local = plant_local - Vector((spec.TURRET_X, 0, spec.YAW_Z))
            phase = pull["phase"]
        arm, grip = arm_target(phase, local, down)
        targets = {"yaw": arm.yaw, "elevation": arm.elevation, "bend": arm.bend, "grip": grip}
        targets["yaw"] = _near(js["yaw"].x, targets["yaw"])
        for k, s in js.items():
            s.target = targets[k]
            if jump:
                s.snap(targets[k])
            else:
                s.step(dt)
        # Keep the tool hanging plumb: the wrist follows the springs above it.
        held = K.ArmPose(js["yaw"].x, js["elevation"].x, js["bend"].x, 0.0)
        tool = math.atan2(*_plane_down(down, held.yaw))
        held.pitch = tool - (held.elevation - held.bend)
        if plant_local is not None and phase is not None and phase < P["bin"]:
            d = plant_local - Vector((spec.MAST_X, spec.MAST_Y, spec.MAST_HEAD))
            head["pan"].target = K.clamp(math.atan2(d.y, d.x) * 0.6, -0.8, 0.8)
            head["tilt"].target = 0.28
        else:
            head["pan"].target, head["tilt"].target = 0.0, 0.1
        for s in head.values():
            if jump:
                s.snap(s.target)
            else:
                s.step(dt)
        out.append(Pose(frame=fr.get("f", idx[n]), root=root, heading=heading, body=body,
                        ankles=ankles[n], normals=normals[n], planted=planted[n],
                        holds=[ft.get("hold", 0) for ft in r["feet"]], arm=held,
                        grip=js["grip"].x, pan=head["pan"].x, tilt=head["tilt"].x, pull=pull,
                        pulled=fr.get("pulled", 0)))
    return out


def _plane_down(down, yaw: float) -> tuple[float, float]:
    """(dz, dr) of world down in the arm's plane, for atan2."""
    dr = down[0] * math.cos(yaw) + down[1] * math.sin(yaw)
    return down[2], dr


def _near(prev: float, a: float) -> float:
    while a - prev > math.pi:
        a -= 2 * math.pi
    while a - prev < -math.pi:
        a += 2 * math.pi
    return a
