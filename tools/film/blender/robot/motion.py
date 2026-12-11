"""Per-frame motion from the film timeline: body, planted feet, swing arcs and two arms.

Inputs are tools/film/timeline/out/{timeline,world}.json (Blender coordinates, fps 24).
- Body: the timeline's body pose (the engine's levelling, bob, sway and pull lean), lowered
  only if a planted foot would be out of reach.
- Feet: every stance (one `hold`) is a single foothold, snapped onto the terrain with this
  robot's pad radius and held constant, so a planted foot cannot slide. Swing arcs between
  footholds are this robot's own: higher than the engine's, to clear the grass.
- Arms: the engine's pull timing (reach, grip, strain, the root giving, lift, swing to the
  bin, release) played by two arms. One arm grips the stem at its base and pulls; the other
  clamps the stem higher up and steadies it through the strain and the
  lift, lets go, and folds away while the puller swings round its own side to the rear
  hopper. Each arm's IK runs through joint springs for overshoot and settle.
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

# Arm waypoints, (yaw, radius, height) of the grasp point about an arm's yaw pivot (body axes).
# Folded: the upper arm flat just over the glass, the forearm beside it rising 7 degrees, the
# closed gripper level and pointing ahead past the nose. Level and that high, it clears a
# front knee even when the gait sets that foot under the nose (frames 200-202 of the chase).
# The pose sits at the IK's singularity (the wrist almost over the shoulder), so it is held
# and blended in joint space, never solved.
REST_JOINTS = K.ArmPose(0.0, math.radians(181), math.radians(174), 0.0)
REST_TILT = math.radians(90)  # tool level, pointing ahead
REST_GRIP = 1.0
REST_ROLL = 0.0  # gripper roll when folded (mirrored per arm; kept as a tuning knob)
_fore = REST_JOINTS.elevation - REST_JOINTS.bend
REST = (0.0, spec.L1 * math.cos(REST_JOINTS.elevation) + spec.L2 * math.cos(_fore)
        + spec.GRASP * math.cos(REST_TILT - math.pi / 2),
        spec.SHOULDER_UP + spec.L1 * math.sin(REST_JOINTS.elevation) + spec.L2 * math.sin(_fore)
        + spec.GRASP * math.sin(REST_TILT - math.pi / 2))
BIN_ABOVE = 0.1  # grasp point above the hopper's mouth at release (the plant hangs below it)
BIN_TILT = 0.75  # tool off plumb toward the bin at release: keeps the wrist within reach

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
    arms: list[K.ArmPose]  # left, right
    grips: list[float]
    rolls: list[float]  # gripper roll about the tool axis, per arm
    pull: dict | None = None
    puller: int | None = None  # the arm pulling this frame's plant (0 left, 1 right)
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


def _cyl(p, off: float) -> tuple[float, float, float]:
    """(yaw, radial in the arm plane, height) of a point about an arm's yaw pivot."""
    return K.plane_yaw(p[0], p[1], off), K.plane_radial(p[0], p[1], off), p[2]


def _pt(c) -> tuple[float, float, float]:
    """Point of (yaw, radius, height); the radius is along the arm plane (offset ignored, as
    the IK is given the yaw)."""
    return (c[1] * math.cos(c[0]), c[1] * math.sin(c[0]), c[2])


def _mix(a, b, u: float, rise: float = 0.0, tuck: float = 0.0):
    """Blend two (yaw, radius, height) waypoints; `rise` arcs up, `tuck` pulls the radius in
    mid-way (an arm swinging over the legs keeps its hand high and close)."""
    k = math.sin(math.pi * K.clamp(u))
    return (K.lerp(a[0], b[0], u), K.lerp(a[1], b[1], u) - tuck * k,
            K.lerp(a[2], b[2], u) + rise * k)


@dataclass
class ArmGoal:
    """Where one arm's grasp point should be: a (yaw, radius, height) waypoint about its yaw
    pivot, the tool's tilt off plumb in the arm plane (positive leans the tool tip outward,
    the wrist back toward the turret) and the grip (0 open .. 1 closed)."""

    way: tuple[float, float, float]
    tilt: float = 0.0
    grip: float = REST_GRIP
    rest: float = 0.0  # 0 .. 1: blend the solved joints toward the folded pose


def _rest() -> ArmGoal:
    return ArmGoal(REST, REST_TILT, REST_GRIP, 1.0)


def _unwind(yaw: float, side: int) -> float:
    """Yaw for the bin swing, wound round the arm's own (outer) side: 0 .. +2pi on the left,
    -2pi .. 0 on the right."""
    if side > 0:
        return yaw % (2 * math.pi)
    return -((-yaw) % (2 * math.pi))


def bin_way(k: int) -> tuple[float, float, float]:
    """Arm k's release waypoint above the hopper mouth."""
    t = spec.turret(k)
    p = (spec.BIN_X - t[0], -t[1], spec.BIN_TOP + BIN_ABOVE - t[2])
    c = _cyl(p, spec.arm_off(k))
    return (_unwind(c[0], spec.SIDES[k]), c[1], c[2])


def lift_curve(phase: float) -> float:
    """Height the plant has come up (m): a centimetre of stretch under strain, then out of the
    ground fast, slowing as the roots clear (0.3 m at `up`)."""
    if phase < P["strain"]:
        return 0.008 * K.smooth(P["closed"], P["strain"], phase)
    u = 1 - (1 - K.clamp((phase - P["strain"]) / (P["up"] - P["strain"]))) ** 2.4
    return 0.008 + 0.292 * u


def puller_goal(k: int, phase: float, base) -> ArmGoal:
    """The arm that grips the stem at its base, pulls it up and drops it in the hopper.
    `base` is the plant's grip point about this arm's yaw pivot."""
    off = spec.arm_off(k)
    g = _cyl(base, off)
    tilt = spec.PULL_TILT
    # Comes in low from behind, under the steadying hand, rather than down past it.
    hover = (g[0], g[1] - 0.12, g[2] + 0.08)
    bw = bin_way(k)
    if phase < P["hover"]:
        u = K.ease((phase - 0.02) / (P["hover"] - 0.02))
        return ArmGoal(hover, K.lerp(REST_TILT, tilt, u), K.lerp(REST_GRIP, 0.0, u), 1 - u)
    closing = K.smooth(P["grip"], P["closed"] - 0.01, phase)
    if phase < P["grip"]:
        u = K.ease((phase - P["hover"]) / (P["grip"] - P["hover"]))
        return ArmGoal(_mix(hover, g, u), tilt, 0.0)
    if phase < P["up"]:
        return ArmGoal((g[0], g[1], g[2] + lift_curve(phase)), tilt, closing)
    lifted = (g[0], g[1], g[2] + lift_curve(1.0))
    if phase < P["bin"]:
        u = K.ease((phase - P["up"]) / (P["bin"] - P["up"]))
        return ArmGoal(_mix(lifted, bw, u, 0.1, 0.18), K.lerp(tilt, BIN_TILT, u), 1.0)
    grip = 1 - K.smooth(P["release"], P["open"], phase)
    if phase < P["back"]:
        return ArmGoal(bw, BIN_TILT, grip)
    u = K.ease((phase - P["back"]) / (1 - P["back"]))
    return ArmGoal(bw, K.lerp(BIN_TILT, REST_TILT, u), REST_GRIP * u, u)


# The steadying arm lets go as the roots break free and is folding away before the carrying
# arm swings past it.
STEADY_OPEN = P["lifted"] + 0.02


def steady_goal(k: int, phase: float, clamp_pt) -> ArmGoal:
    """The arm that clamps a stem low on its own side of the crown and holds the plant steady
    through the strain and the break, lets go and folds away while the other arm carries it."""
    off = spec.arm_off(k)
    c = _cyl(clamp_pt, off)
    tilt = spec.STEADY_TILT
    pre = (c[0], c[1] - 0.09, c[2] + 0.06)
    if phase < P["hover"]:
        u = K.ease(phase / P["hover"])
        return ArmGoal(pre, K.lerp(REST_TILT, tilt, u), K.lerp(REST_GRIP, 0.0, u), 1 - u)
    if phase < P["grip"] - 0.03:
        u = K.ease((phase - P["hover"]) / (P["grip"] - 0.03 - P["hover"]))
        return ArmGoal(_mix(pre, c, u), tilt, 0.0)
    grip = K.smooth(P["grip"] - 0.03, P["closed"] - 0.04, phase)
    grip *= 1 - K.smooth(STEADY_OPEN, STEADY_OPEN + 0.04, phase)
    held = (c[0], c[1], c[2] + lift_curve(min(phase, STEADY_OPEN)))
    if phase < STEADY_OPEN + 0.04:
        return ArmGoal(held, tilt, grip)
    back = (held[0], held[1] - 0.12, held[2] + 0.08)
    if phase < STEADY_OPEN + 0.1:
        u = K.ease((phase - STEADY_OPEN - 0.04) / 0.06)
        return ArmGoal(_mix(held, back, u), tilt, 0.0)
    u = K.ease((phase - STEADY_OPEN - 0.1) / (P["bin"] - STEADY_OPEN - 0.1))
    return ArmGoal(back, K.lerp(tilt, REST_TILT, u), K.lerp(0.0, REST_GRIP, u), u)


def puller_of(plant_body, camera_body=None) -> int:
    """Which arm pulls: the one on the camera's side, so the steadying arm works behind it
    and the pull reads as one clean arm at chase distance (either way round keeps the links
    >= 7.5 cm apart). Without a camera, the arm on the far side of the plant."""
    if camera_body is not None:
        return 0 if camera_body[1] >= 0 else 1
    return 1 if plant_body[1] >= 0 else 0


def arm_goals(phase: float | None, stem, puller: int | None = None) -> list[ArmGoal]:
    """Both arms' goals for a pull phase. `stem` is the plant's (base grip, steady clamp)
    points in the body frame (from world points on the vertical stem); None folds both.
    `puller` picks the pulling arm (default `puller_of`)."""
    if phase is None or stem is None:
        return [_rest(), _rest()]
    k = puller_of(stem[0]) if puller is None else puller
    out = []
    for j in range(2):
        t = spec.turret(j)
        p = stem[0] if j == k else stem[1]
        spread = 0.0 if j == k else spec.SIDES[j] * spec.STEADY_SPREAD
        p = (p[0] - t[0], p[1] + spread - t[1], p[2] - t[2])
        out.append(puller_goal(j, phase, p) if j == k else steady_goal(j, phase, p))
    return out


def stem_points(body: Matrix, root_world) -> tuple[tuple, tuple]:
    """A plant's base grip and steady clamp points (body frame), up its vertical stem."""
    inv = body.inverted()
    r = Vector(root_world)
    return (tuple(inv @ (r + Vector((0, 0, spec.GRASP_HEIGHT)))),
            tuple(inv @ (r + Vector((0, 0, spec.STEADY_HEIGHT)))))


def tool_dir(yaw: float, plumb, tilt: float) -> tuple[float, float, float]:
    """The tool direction (body axes) `tilt` off `plumb` (world down, body axes) in the arm
    plane at `yaw`."""
    dz, dr = _plane_down(plumb, yaw)
    a = math.atan2(dz, dr) + tilt
    return (math.cos(a) * math.cos(yaw), math.cos(a) * math.sin(yaw), math.sin(a))


def goal_pose(k: int, g: ArmGoal, plumb) -> K.ArmPose:
    """Joints for one arm's goal: IK for its waypoint, blended toward the folded pose by
    `g.rest` (the wrist pitch is set later, from the tilt)."""
    if g.rest >= 1.0:
        return K.ArmPose(REST_JOINTS.yaw, REST_JOINTS.elevation, REST_JOINTS.bend, 0.0)
    yaw = g.way[0]
    a = K.arm_ik(_pt(g.way), tool_dir(yaw, plumb, g.tilt), yaw, spec.arm_off(k))
    if g.rest > 0.0:
        w = g.rest
        # Yaws are wound round each arm's own side (bin_way), so plain 0 unwinds outboard.
        a = K.ArmPose(K.lerp(a.yaw, REST_JOINTS.yaw, w), K.lerp(a.elevation, REST_JOINTS.elevation, w),
                      K.lerp(a.bend, REST_JOINTS.bend, w), a.pitch)
    return a


class ArmFollower:
    """Joint springs for one arm: overshoot and settle, the wrist set last so the tool holds
    its tilt off plumb whatever the springs above it are doing."""

    def __init__(self) -> None:
        self.s = {"yaw": K.Spring(13, 0.82), "elevation": K.Spring(13, 0.72),
                  "bend": K.Spring(15, 0.7), "grip": K.Spring(24, 0.9),
                  "tilt": K.Spring(12, 0.85), "roll": K.Spring(12, 0.85)}

    def step(self, target: K.ArmPose, grip: float, tilt: float, plumb, dt: float,
             jump: bool, roll: float = 0.0) -> tuple[K.ArmPose, float, float]:
        tg = {"yaw": _near(self.s["yaw"].x, target.yaw), "elevation": target.elevation,
              "bend": target.bend, "grip": grip, "tilt": tilt, "roll": roll}
        for key, sp in self.s.items():
            sp.target = tg[key]
            if jump:
                sp.snap(tg[key])
            else:
                sp.step(dt)
        held = K.ArmPose(self.s["yaw"].x, self.s["elevation"].x, self.s["bend"].x, 0.0)
        return with_tool(held, plumb, self.s["tilt"].x), self.s["grip"].x, self.s["roll"].x


def with_tool(a: K.ArmPose, plumb, tilt: float) -> K.ArmPose:
    """`a` with the wrist pitched so the tool hangs `tilt` off plumb in the arm's plane."""
    dz, dr = _plane_down(plumb, a.yaw)
    return K.ArmPose(a.yaw, a.elevation, a.bend,
                     math.atan2(dz, dr) + tilt - (a.elevation - a.bend))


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
    arms = [ArmFollower(), ArmFollower()]
    pullers: dict = {}  # plant id -> pulling arm, fixed for the whole pull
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
        # Arm targets.
        rot = body.to_3x3().normalized()
        plumb = tuple(rot.inverted() @ Vector((0, 0, -1)))
        pull = r.get("pull")
        phase = None
        stem = None
        puller = None
        if pull is not None and pull["plant"] in broom:
            stem = stem_points(body, broom[pull["plant"]]["pos"])
            phase = pull["phase"]
            if pull["plant"] not in pullers:
                cam = fr.get("camera", {}).get("wide", {}).get("pos")
                cam_body = tuple(body.inverted() @ Vector(cam)) if cam else None
                pullers[pull["plant"]] = puller_of(stem[0], cam_body)
            puller = pullers[pull["plant"]]
        held, grips, rolls = [], [], []
        for k, g in enumerate(arm_goals(phase, stem, puller)):
            a, gr, ro = arms[k].step(goal_pose(k, g, plumb), g.grip, g.tilt, plumb, dt, jump,
                                     REST_ROLL * spec.SIDES[k] * g.rest)
            held.append(a)
            grips.append(gr)
            rolls.append(ro)
        out.append(Pose(frame=fr.get("f", idx[n]), root=root, heading=heading, body=body,
                        ankles=ankles[n], normals=normals[n], planted=planted[n],
                        holds=[ft.get("hold", 0) for ft in r["feet"]], arms=held,
                        grips=grips, rolls=rolls, pull=pull,
                        puller=puller,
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
