"""The drone's flight, planned per frame from the dock's world track (pure numpy, no bpy).

Phases, in film frames (24 fps; the drone flies in screen time even where the film is a
time-lapse, so its accelerations stay a real drone's):

    launch .. lift     on the dock, props spooling idle -> hover
    lift .. hover      straight up LIFT_HEIGHT, anchored where the dock was at lift-off
    hover .. depart    a short hover (ground effect: most wobble here)
    depart .. final    a C2 spline through the path waypoints to APPROACH_HEIGHT over the dock;
                       from `track` on it follows the dock as the robot walks
    final .. land      straight down onto the dock, in the dock's frame (it tracks precisely)
    land ..            on the dock, props spinning down

Attitude comes from the planned acceleration, as a multirotor flies: the thrust axis is
a + g (so it banks into turns and pitches into speed changes), yaw follows the velocity
once it is moving and the dock's heading near it. On the dock the drone is the dock.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

try:
    from . import spec
except ImportError:  # loaded on its own by the tests
    import spec  # type: ignore[no-redef]

UP = np.array([0.0, 0.0, 1.0])
YAW_RATE = 90.0  # degrees per second
TRACK_SPEED = (
    1.5  # m/s: the fastest dock the drone follows in (the robot walks under 1)
)


# ---------------------------------------------------------------------------------------------
# Small numeric helpers


def smoothstep(e0, e1, x):
    t = np.clip((np.asarray(x, dtype=float) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def gaussian(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian smoothing along axis 0, edges held (no pull toward zero)."""
    if sigma <= 0:
        return a.copy()
    r = math.ceil(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    pad = np.concatenate([np.repeat(a[:1], r, 0), a, np.repeat(a[-1:], r, 0)])
    out = np.empty_like(a, dtype=float)
    flat = pad.reshape(len(pad), -1)
    res = out.reshape(len(a), -1)
    for j in range(flat.shape[1]):
        res[:, j] = np.convolve(flat[:, j], k, mode="valid")
    return out


def quintic(p0, v0, a0, p1, v1, a1, T: float):
    """Coefficients (c0..c5, highest last) of the quintic matching position, velocity and
    acceleration at both ends of [0, T]; works on arrays of any shape (broadcast)."""
    p0, v0, a0, p1, v1, a1 = (
        np.asarray(x, dtype=float) for x in (p0, v0, a0, p1, v1, a1)
    )
    M = np.array(
        [
            [T**3, T**4, T**5],
            [3 * T**2, 4 * T**3, 5 * T**4],
            [6 * T, 12 * T**2, 20 * T**3],
        ]
    )
    rhs = np.stack(
        [
            p1 - (p0 + v0 * T + 0.5 * a0 * T * T),
            v1 - (v0 + a0 * T),
            a1 - a0,
        ]
    )
    c345 = np.linalg.solve(M, rhs.reshape(3, -1)).reshape(rhs.shape)
    return [p0, v0, 0.5 * a0, c345[0], c345[1], c345[2]]


def poly(c, t):
    t = np.asarray(t, dtype=float)
    return sum(ck * t**k for k, ck in enumerate(c))


def clamped_spline(tk: np.ndarray, yk: np.ndarray, t: np.ndarray) -> np.ndarray:
    """C2 cubic spline through (tk, yk) with zero velocity at both ends, sampled at t.

    yk is (n, d); returns (len(t), d)."""
    tk = np.asarray(tk, dtype=float)
    yk = np.asarray(yk, dtype=float)
    n = len(tk)
    h = np.diff(tk)
    A = np.zeros((n, n))
    B = np.zeros((n, yk.shape[1]))
    # Clamped ends (first derivative 0): 2h0 M0 + h0 M1 = 6 (y1 - y0) / h0, likewise at the end.
    A[0, 0], A[0, 1] = 2 * h[0], h[0]
    B[0] = 6 * (yk[1] - yk[0]) / h[0]
    A[-1, -2], A[-1, -1] = h[-1], 2 * h[-1]
    B[-1] = -6 * (yk[-1] - yk[-2]) / h[-1]
    for i in range(1, n - 1):
        A[i, i - 1], A[i, i], A[i, i + 1] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
        B[i] = 6 * ((yk[i + 1] - yk[i]) / h[i] - (yk[i] - yk[i - 1]) / h[i - 1])
    M = np.linalg.solve(A, B)
    k = np.clip(np.searchsorted(tk, t, side="right") - 1, 0, n - 2)
    t0, t1 = tk[k], tk[k + 1]
    hh = (t1 - t0)[:, None]
    a = ((t1 - t)[:, None]) / hh
    b = ((t - t0)[:, None]) / hh
    return (
        a * yk[k]
        + b * yk[k + 1]
        + ((a**3 - a) * M[k] + (b**3 - b) * M[k + 1]) * hh * hh / 6.0
    )


# Quaternions (w, x, y, z) -------------------------------------------------------------------


def mat_to_quat(R: np.ndarray) -> np.ndarray:
    R = np.asarray(R, dtype=float)
    out = np.empty(R.shape[:-2] + (4,))
    for idx in np.ndindex(R.shape[:-2]):
        m = R[idx]
        tr = m[0, 0] + m[1, 1] + m[2, 2]
        if tr > 0:
            s = math.sqrt(tr + 1.0) * 2
            q = (
                (0.25 * s),
                (m[2, 1] - m[1, 2]) / s,
                (m[0, 2] - m[2, 0]) / s,
                (m[1, 0] - m[0, 1]) / s,
            )
        elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
            s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
            q = (
                (m[2, 1] - m[1, 2]) / s,
                0.25 * s,
                (m[0, 1] + m[1, 0]) / s,
                (m[0, 2] + m[2, 0]) / s,
            )
        elif m[1, 1] > m[2, 2]:
            s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
            q = (
                (m[0, 2] - m[2, 0]) / s,
                (m[0, 1] + m[1, 0]) / s,
                0.25 * s,
                (m[1, 2] + m[2, 1]) / s,
            )
        else:
            s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
            q = (
                (m[1, 0] - m[0, 1]) / s,
                (m[0, 2] + m[2, 0]) / s,
                (m[1, 2] + m[2, 1]) / s,
                0.25 * s,
            )
        out[idx] = q
    return out / np.linalg.norm(out, axis=-1, keepdims=True)


def quat_to_mat(q: np.ndarray) -> np.ndarray:
    q = np.asarray(q, dtype=float)
    w, x, y, z = (q[..., i] for i in range(4))
    return np.stack(
        [
            np.stack(
                [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], -1
            ),
            np.stack(
                [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], -1
            ),
            np.stack(
                [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], -1
            ),
        ],
        -2,
    )


def quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = (a[..., i] for i in range(4))
    bw, bx, by, bz = (b[..., i] for i in range(4))
    return np.stack(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ],
        -1,
    )


def slerp(a: np.ndarray, b: np.ndarray, t: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float).copy()
    t = np.asarray(t, dtype=float)[..., None]
    d = np.sum(a * b, -1, keepdims=True)
    b = np.where(d < 0, -b, b)
    d = np.abs(d)
    th = np.arccos(np.clip(d, -1, 1))
    s = np.sin(th)
    small = s < 1e-6
    wa = np.where(small, 1 - t, np.sin((1 - t) * th) / np.where(small, 1, s))
    wb = np.where(small, t, np.sin(t * th) / np.where(small, 1, s))
    q = wa * a + wb * b
    return q / np.linalg.norm(q, axis=-1, keepdims=True)


def continuous(q: np.ndarray) -> np.ndarray:
    """Flip signs so consecutive quaternions stay in one hemisphere (clean interpolation)."""
    q = q.copy()
    for i in range(1, len(q)):
        if np.dot(q[i], q[i - 1]) < 0:
            q[i] = -q[i]
    return q


# ---------------------------------------------------------------------------------------------
# Paths


def scan_loop(
    center,
    radius: float,
    z: float,
    n: int = 8,
    start_deg: float = 0.0,
    turns: float = 1.0,
) -> list[tuple[float, float, float]]:
    """Waypoints of an overwatch circle (counter-clockwise), `turns` times round."""
    m = max(2, round(n * turns))
    out = []
    for k in range(m + 1):
        a = math.radians(start_deg) + 2 * math.pi * turns * k / m
        out.append(
            (center[0] + radius * math.cos(a), center[1] + radius * math.sin(a), z)
        )
    return out


def natural_spline(uk: np.ndarray, yk: np.ndarray, u: np.ndarray) -> np.ndarray:
    """C2 cubic spline through (uk, yk) with free (zero-curvature) ends, sampled at u."""
    uk = np.asarray(uk, dtype=float)
    yk = np.asarray(yk, dtype=float)
    n = len(uk)
    h = np.diff(uk)
    A = np.zeros((n, n))
    B = np.zeros((n, yk.shape[1]))
    A[0, 0] = A[-1, -1] = 1.0
    for i in range(1, n - 1):
        A[i, i - 1], A[i, i], A[i, i + 1] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
        B[i] = 6 * ((yk[i + 1] - yk[i]) / h[i] - (yk[i] - yk[i - 1]) / h[i - 1])
    M = np.linalg.solve(A, B)
    k = np.clip(np.searchsorted(uk, u, side="right") - 1, 0, n - 2)
    u0, u1 = uk[k], uk[k + 1]
    hh = (u1 - u0)[:, None]
    a = ((u1 - u)[:, None]) / hh
    b = ((u - u0)[:, None]) / hh
    return (
        a * yk[k]
        + b * yk[k + 1]
        + ((a**3 - a) * M[k] + (b**3 - b) * M[k + 1]) * hh * hh / 6.0
    )


def retime(
    pts: np.ndarray,
    times: np.ndarray,
    a_lat: float = 4.5,
    a_long: float = 4.0,
    smooth_s: float = 0.2,
    n: int = 6000,
) -> np.ndarray:
    """Positions at `times` (from 0) along a smooth curve through `pts`, at rest at both ends.

    The speed along the curve is the most a drone would hold under CRUISE, `a_lat` in the
    turns and `a_long` speeding up and slowing down; the whole profile is then stretched to
    take exactly times[-1] (if that needs more than the limits, a warning says so). The speed
    is then Gaussian-smoothed in time (no steps in acceleration), still at rest at both ends."""
    pts = np.asarray(pts, dtype=float)
    chord = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    uk = np.concatenate([[0.0], np.cumsum(np.maximum(chord, 1e-6))])
    u = np.linspace(0.0, uk[-1], n)
    geo = natural_spline(uk, pts, u)
    ds = np.linalg.norm(np.diff(geo, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(ds)])
    tan = np.gradient(geo, s, axis=0)
    tan /= np.linalg.norm(tan, axis=1, keepdims=True)
    kappa = np.linalg.norm(np.gradient(tan, s, axis=0), axis=1)
    v = np.minimum(spec.CRUISE, np.sqrt(a_lat / np.maximum(kappa, 1e-6)))
    v[0] = v[-1] = 0.0
    for i in range(1, n):
        v[i] = min(v[i], math.sqrt(v[i - 1] ** 2 + 2 * a_long * ds[i - 1]))
    for i in range(n - 2, -1, -1):
        v[i] = min(v[i], math.sqrt(v[i + 1] ** 2 + 2 * a_long * ds[i]))
    vm = 0.5 * (v[1:] + v[:-1])
    tt = np.concatenate([[0.0], np.cumsum(ds / np.maximum(vm, 1e-3))])
    T = float(times[-1])
    # Jerk: the speed profile is Gaussian-smoothed in time, at rest beyond both ends, so the
    # profile itself runs in the middle of [0, T] with a rest margin of 3 sigma either side.
    pad = 3 * smooth_s
    inner = T - 2 * pad
    if tt[-1] > inner * 1.001:
        print(
            f"[drone] path needs {tt[-1]:.1f} s at the limits, has {inner:.1f} s: flying it faster"
        )
    tt *= inner / tt[-1]
    m = 4000
    tg = np.linspace(0.0, T, m)
    dtg = tg[1] - tg[0]
    sg = np.interp(tg - pad, tt, s, left=0.0, right=s[-1])
    vg = np.gradient(sg, dtg)
    r = math.ceil(3 * smooth_s / dtg)
    ker = np.exp(-0.5 * ((np.arange(-r, r + 1) * dtg) / smooth_s) ** 2)
    ker /= ker.sum()
    vs = np.convolve(vg, ker, mode="same")
    sg = np.concatenate([[0.0], np.cumsum(0.5 * (vs[1:] + vs[:-1]) * dtg)])
    sg *= s[-1] / sg[-1]
    sf = np.interp(times, tg, sg)
    return np.stack([np.interp(sf, s, geo[:, j]) for j in range(3)], -1)


def teardrop(
    dock, heading: float, out: float = 15.0, width: float = 4.5, height: float = 11.0
) -> list[tuple[float, float, float]]:
    """Waypoints of an overwatch pass: climb out along `heading` (rad) to `out` metres from the
    dock at `height` above it, a teardrop turn `width` either side, and back toward the dock.

    Short enough for a ~10 s sortie at a real drone's accelerations; a full orbit of the work
    area needs 20 s or more."""
    c, s = math.cos(heading), math.sin(heading)
    d = np.array([c, s, 0.0])
    side = np.array([-s, c, 0.0])
    z = np.array([0.0, 0.0, 1.0])
    D = np.asarray(dock, dtype=float)
    pts = [
        D + d * out * 0.35 + z * height * 0.7,
        D + d * out * 0.8 + side * width + z * height,
        D + d * out + z * height,
        D + d * out * 0.8 - side * width + z * height,
        D + d * out * 0.35 + z * height * 0.75,
    ]
    return [tuple(float(v) for v in p) for p in pts]


def overwatch(dock_a, dock_b, height: float = 10.0, weave: float = 3.0, n: int = 4):
    """Waypoints from over the launch dock to over the landing dock: a scanning weave
    (alternating `weave` metres either side of the line) `height` above the line between
    them. Where the two docks are close, an out-and-back teardrop instead."""
    a = np.asarray(dock_a, dtype=float)
    b = np.asarray(dock_b, dtype=float)
    d = b - a
    dist = float(np.hypot(d[0], d[1]))
    if dist < 12.0:
        return teardrop(
            a, math.atan2(d[1], d[0]) if dist > 1 else 0.7, height=height * 0.9
        )
    side = np.array([-d[1], d[0], 0.0]) / dist
    out = []
    for k in range(n):
        u = (k + 1) / (n + 1)
        p = a + d * u + side * weave * (1 if k % 2 == 0 else -1)
        p[2] = a[2] + (b[2] - a[2]) * u + height
        out.append(tuple(float(v) for v in p))
    return out


# ---------------------------------------------------------------------------------------------
# The plan


@dataclass
class Flight:
    frames: np.ndarray  # (N,) global frames
    pos: (
        np.ndarray
    )  # (N, 3) world position of the drone origin (between the skid soles)
    quat: np.ndarray  # (N, 4) world rotation (w, x, y, z), sign-continuous
    rpm: np.ndarray  # (N,) prop speed
    angle: (
        np.ndarray
    )  # (N,) accumulated prop angle (rad) at each frame, counter-clockwise
    thrust: np.ndarray  # (N,) total thrust over hover thrust (0 when stopped)
    above_dock: np.ndarray  # (N,) height above the dock it left / is coming back to (m)
    marks: dict = field(default_factory=dict)

    def at(self, frame: int) -> int:
        return int(frame - self.frames[0])


def _yaw_of(R: np.ndarray) -> np.ndarray:
    return np.arctan2(R[..., 1, 0], R[..., 0, 0])


def _frame_from(thrust_dir: np.ndarray, yaw: np.ndarray) -> np.ndarray:
    """Rotation whose z is `thrust_dir` and whose x points along `yaw` as nearly as it can."""
    z = thrust_dir / np.linalg.norm(thrust_dir, axis=-1, keepdims=True)
    h = np.stack([np.cos(yaw), np.sin(yaw), np.zeros_like(yaw)], -1)
    x = h - np.sum(h * z, -1, keepdims=True) * z
    x /= np.linalg.norm(x, axis=-1, keepdims=True)
    y = np.cross(z, x)
    return np.stack([x, y, z], -1)


def wobble(
    frames: np.ndarray, seed: int = 3, lo: float = 0.6, hi: float = 3.2
) -> np.ndarray:
    """(N, 3) smooth noise in about [-1, 1]: four incommensurate sines per axis between `lo`
    and `hi` Hz (repeatable)."""
    rng = np.random.default_rng(seed)
    t = np.asarray(frames, dtype=float) / 24.0
    out = np.zeros((len(t), 3))
    for ax in range(3):
        for _ in range(4):
            f = rng.uniform(lo, hi)
            out[:, ax] += (
                np.sin(2 * math.pi * f * t + rng.uniform(0, 2 * math.pi)) / 2.5
            )
    return out


def plan(
    frames,
    dock_pos,
    dock_rot,
    launch: int,
    land: int,
    path,
    fps: int = 24,
) -> Flight:
    """Plan the sortie. `frames` are consecutive global frames; `dock_pos` (N, 3) and
    `dock_rot` (N, 3, 3) the dock's world track on them; `path` world waypoints (x, y, z)."""
    frames = np.asarray(frames, dtype=int)
    P_dock = np.asarray(dock_pos, dtype=float)
    R_dock = np.asarray(dock_rot, dtype=float)
    N = len(frames)
    dt = 1.0 / fps
    f0 = int(frames[0])
    if not np.all(np.diff(frames) == 1):
        raise ValueError("frames must be consecutive")
    i_launch = launch - f0
    i_lift = i_launch + round(spec.SPOOL_S * fps)
    i_hover = i_lift + round(spec.LIFT_S * fps)
    i_depart = i_hover + round(spec.HOLD_S * fps)
    i_land = land - f0
    i_final = i_land - round(spec.DESCENT_S * fps)
    i_track = i_final - round(spec.TRACK_S * fps)
    if i_launch < 1 or i_land > N - 1:
        raise ValueError("launch and land must lie inside the frames")
    if (i_final - i_depart) * dt < 4.0:
        raise ValueError(
            "land too soon after launch: needs at least 4 s between hovers"
        )
    t = (frames - f0) * dt

    pos = P_dock.copy()  # on the dock wherever nothing else is said
    # Where the drone heads for when it comes back: the dock, built backward from touchdown.
    # It follows each step the dock makes at walking speed and ignores faster ones, so it is the
    # dock exactly wherever the robot walks; in the overview's time-lapse (rows a second) it
    # waits where the robot will stop instead of chasing it.
    P_aim = P_dock.copy()
    step = TRACK_SPEED * dt
    R_aim = R_dock.copy()
    for i in range(i_land - 1, -1, -1):
        dd = P_dock[i] - P_dock[i + 1]
        if float(np.linalg.norm(dd)) <= step:
            P_aim[i] = P_aim[i + 1] + dd
            R_aim[i] = R_aim[i + 1] @ (R_dock[i + 1].T @ R_dock[i])
        else:
            P_aim[i] = P_aim[i + 1]
            R_aim[i] = R_aim[i + 1]
    P_aim = gaussian(P_aim, 3.0)
    pin = smoothstep(i_land - 0.5 * fps, i_land, np.arange(N))[:, None]
    P_aim += (P_dock[i_land] - P_aim[i_land]) * pin
    P_aim[i_land:] = P_dock[i_land:]

    # Lift: straight up from where the dock was, carrying the dock's velocity off and losing it.
    anchor = P_dock[i_lift].copy()
    v_dock = (P_dock[min(i_lift + 1, N - 1)] - P_dock[i_lift - 1]) / (2 * dt)
    v_dock[2] = 0.0
    sp0 = float(np.linalg.norm(v_dock))
    if sp0 > TRACK_SPEED:
        v_dock *= TRACK_SPEED / sp0
    tau = 0.5
    T_lift = (i_hover - i_lift) * dt
    c_lift = quintic(0.0, 0.0, 0.0, spec.LIFT_HEIGHT, 0.0, 0.0, T_lift)
    seg = slice(i_lift, i_depart + 1)
    tt = t[seg] - t[i_lift]
    up = np.where(tt < T_lift, poly(c_lift, np.minimum(tt, T_lift)), spec.LIFT_HEIGHT)
    drift = v_dock[None, :] * tau * (1 - np.exp(-tt / tau))[:, None]
    pos[seg] = anchor + drift + up[:, None] * UP

    # Cruise: through the path to the approach point over the dock, timed like a drone flies.
    start = pos[i_depart].copy()
    end = P_aim[i_final] + spec.APPROACH_HEIGHT * UP
    pts = np.array([start, *[np.asarray(p, dtype=float) for p in path], end])
    seg = slice(i_depart, i_final + 1)
    pos[seg] = retime(pts, t[seg] - t[i_depart])
    # Follow the dock in: the offset it has walked since the plan's final hover fades in.
    k = np.arange(i_track, i_final + 1)
    wt = smoothstep(i_track, i_final, k)[:, None]
    pos[k] += (P_aim[k] - P_aim[i_final]) * wt

    # Final descent in the dock's frame: a quintic from the approach hover to the pad,
    # touching down at 0.25 m/s (a firm, deliberate landing, not a float).
    T_d = (i_land - i_final) * dt
    c_d = quintic(spec.APPROACH_HEIGHT, 0.0, 0.0, 0.0, -0.25, 0.0, T_d)
    k = np.arange(i_final, i_land + 1)
    h = poly(c_d, t[k] - t[i_final])
    h[-1] = 0.0
    pos[k] = P_aim[k] + h[:, None] * UP

    # Height above the dock it left, then above the dock it is coming back to.
    to_aim = smoothstep(i_depart, i_final, np.arange(N))[:, None]
    P_ref = P_dock * (1 - to_aim) + P_aim * to_aim
    q_ref = slerp(mat_to_quat(R_dock), mat_to_quat(R_aim), to_aim[:, 0])
    R_ref = quat_to_mat(q_ref)
    above = pos[:, 2] - P_ref[:, 2]
    air = np.zeros(N)
    flying = np.zeros(N, dtype=bool)
    flying[i_lift + 1 : i_land] = True
    air[flying] = smoothstep(0.0, 0.25, above[flying])

    # Small, slow position drift, strongest in ground effect (slow, or its acceleration
    # would tip the whole drone about: the quick shiver is the attitude wobble below).
    low = 1.0 - 0.8 * smoothstep(0.4, 2.5, above)
    drift_n = wobble(frames, seed=5, lo=0.25, hi=0.8)
    pos += drift_n * np.array([0.02, 0.02, 0.01]) * (air * low)[:, None]
    wob = wobble(frames)

    # Attitude from acceleration.
    vel = np.gradient(pos, dt, axis=0)
    acc = gaussian(np.gradient(vel, dt, axis=0), 1.5)
    thrust_vec = acc + spec.G * UP
    tilt = np.arccos(
        np.clip(thrust_vec[:, 2] / np.linalg.norm(thrust_vec, axis=1), -1, 1)
    )
    over = tilt > spec.MAX_TILT
    if np.any(over):
        horiz = thrust_vec[over, :2]
        scale = spec.G * math.tan(spec.MAX_TILT) / np.linalg.norm(horiz, axis=1)
        thrust_vec[over, :2] = horiz * scale[:, None]
        thrust_vec[over, 2] = spec.G
    yaw_dock = _yaw_of(R_ref)
    sp = np.linalg.norm(vel[:, :2], axis=1)
    wv = smoothstep(1.0, 3.0, sp) * air
    dirx = (1 - wv) * np.cos(yaw_dock) + wv * np.cos(np.arctan2(vel[:, 1], vel[:, 0]))
    diry = (1 - wv) * np.sin(yaw_dock) + wv * np.sin(np.arctan2(vel[:, 1], vel[:, 0]))
    yaw = np.unwrap(np.arctan2(diry, dirx))
    # A camera drone yaws at most ~90 degrees a second in normal flight.
    lim = math.radians(YAW_RATE) * dt
    for i in range(1, N):
        yaw[i] = yaw[i - 1] + float(np.clip(yaw[i] - yaw[i - 1], -lim, lim))
    yaw = gaussian(yaw, 6.0)
    R_fly = _frame_from(thrust_vec, yaw)
    q_fly = mat_to_quat(R_fly)
    # Attitude wobble: a degree or two about x and y in ground effect, less up high.
    amp = np.radians(1.6) * air * low
    for ax, col in ((0, 1), (1, 2)):
        half = 0.5 * amp * wob[:, col]
        dq = np.zeros((N, 4))
        dq[:, 0] = np.cos(half)
        dq[:, 1 + ax] = np.sin(half)
        q_fly = quat_mul(q_fly, dq)
    quat = continuous(slerp(q_ref, q_fly, air))
    quat[: i_lift + 1] = mat_to_quat(R_dock[: i_lift + 1])
    quat[i_land:] = mat_to_quat(R_dock[i_land:])
    quat = continuous(quat)

    # Props: spool up on the dock, hover rpm in the air scaled by thrust, spin down after.
    rpm = np.zeros(N)
    ts = (np.arange(N) - i_launch) * dt
    spool = spec.RPM_IDLE * smoothstep(0.0, 0.2, ts) + (
        spec.RPM_HOVER * 1.04 - spec.RPM_IDLE
    ) * smoothstep(0.25, spec.SPOOL_S, ts)
    rpm[i_launch : i_lift + 1] = spool[i_launch : i_lift + 1]
    tn = np.linalg.norm(thrust_vec, axis=1) / spec.G
    rpm[i_lift + 1 : i_land] = spec.RPM_HOVER * np.sqrt(tn[i_lift + 1 : i_land])
    # Lift-off itself takes a little more than hover.
    rpm[i_lift + 1 : i_land] *= 1.0 + 0.04 * (
        1 - smoothstep(0.0, 0.6, above[i_lift + 1 : i_land])
    )
    td = (np.arange(N) - i_land) * dt
    after = np.arange(N) >= i_land
    down = spec.RPM_HOVER * (
        1 - smoothstep(0.0, 0.25, td)
    ) + spec.RPM_IDLE * smoothstep(0.0, 0.25, td) * (
        1 - smoothstep(0.35, spec.SPIN_DOWN_S, td)
    )
    rpm[after] = down[after]
    rpm = gaussian(rpm, 1.0)
    rpm[:i_launch] = 0.0
    rpm[rpm < 1.0] = 0.0
    angle = np.concatenate([[0.0], np.cumsum(rpm[:-1] / 60.0 * 2 * math.pi * dt)])
    thrust = (rpm / spec.RPM_HOVER) ** 2

    marks = {
        "launch": launch,
        "lift": f0 + i_lift,
        "hover": f0 + i_hover,
        "depart": f0 + i_depart,
        "track": f0 + i_track,
        "final": f0 + i_final,
        "land": land,
    }
    return Flight(frames, pos, quat, rpm, angle, thrust, pos[:, 2] - P_ref[:, 2], marks)
