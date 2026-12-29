"""Camera positions and depth for a browser's video, from overlapping windows of frames.

A multi-view model (Depth Anything 3, Apache-2.0) gives each window of keyframes its
own cameras and depth, in its own frame and scale. Windows overlap by a few frames, so
each new window is fitted to the running track with a similarity transform on the
shared cameras (Umeyama). The first window sets the track's frame: turned so gravity
from the browser's motion sensors points down -Y, scaled to metres by a metric depth
model on the same frames. The protocol's camera looks down -Z with +Y up; the models
use OpenCV's (+Z forward, +Y down), so poses change axes on the way in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

#: OpenCV camera axes to the protocol's (flip Y and Z).
CV_TO_GL = np.diag([1.0, -1.0, -1.0, 1.0])
#: The live protocol's depth grid.
GRID = (80, 60)


def quaternion(r: np.ndarray) -> np.ndarray:
    """Unit xyzw quaternion of a rotation matrix."""
    m = r
    t = np.trace(m)
    if t > 0:
        s = np.sqrt(t + 1.0) * 2
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, s / 4]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = [s / 4, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = [(m[0, 1] + m[1, 0]) / s, s / 4, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, s / 4, (m[1, 0] - m[0, 1]) / s]
    out = np.array(q, dtype=float)
    out /= np.linalg.norm(out)
    return out if out[3] >= 0 else -out


def pose7(c2w: np.ndarray) -> list[float]:
    """Translation xyz then quaternion xyzw, as the pose packet carries them."""
    return [*map(float, c2w[:3, 3]), *map(float, quaternion(c2w[:3, :3]))]


def gl_from_w2c(w2c: np.ndarray) -> np.ndarray:
    """An OpenCV world-to-camera 3x4 as a protocol camera-to-world 4x4."""
    m = np.eye(4)
    m[:3, :4] = w2c
    return np.linalg.inv(m) @ CV_TO_GL


@dataclass(frozen=True)
class Sim3:
    scale: float = 1.0
    rotation: np.ndarray = field(default_factory=lambda: np.eye(3))
    translation: np.ndarray = field(default_factory=lambda: np.zeros(3))

    def apply(self, c2w: np.ndarray) -> np.ndarray:
        out = np.eye(4)
        out[:3, :3] = self.rotation @ c2w[:3, :3]
        out[:3, 3] = self.scale * (self.rotation @ c2w[:3, 3]) + self.translation
        return out


def umeyama(source: np.ndarray, target: np.ndarray) -> Sim3:
    """Least-squares similarity taking source points onto target points (N >= 3)."""
    mu_s, mu_t = source.mean(0), target.mean(0)
    s, t = source - mu_s, target - mu_t
    variance = (s**2).sum() / len(s)
    u, d, vt = np.linalg.svd(t.T @ s / len(s))
    sign = np.eye(3)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[2, 2] = -1
    rotation = u @ sign @ vt
    scale = float(np.trace(np.diag(d) @ sign) / variance) if variance > 1e-12 else 1.0
    return Sim3(scale, rotation, mu_t - scale * rotation @ mu_s)


def fit(shared: Sequence[tuple[np.ndarray, np.ndarray]]) -> Sim3 | None:
    """Window-to-track transform from cameras both hold: (window c2w, track c2w) pairs.

    Camera centres fix scale and position. With fewer than three, or centres too close
    together to fix a rotation, the orientations of the shared cameras decide it."""
    if not shared:
        return None
    window = np.array([a[:3, 3] for a, _ in shared])
    track = np.array([b[:3, 3] for _, b in shared])
    spread = np.linalg.norm(window - window.mean(0), axis=1).max()
    if len(shared) >= 3 and spread > 1e-3:
        sim = umeyama(window, track)
        # Keep the centres' scale and position, take rotation from the cameras when the
        # centres lie almost on a line (a straight walk leaves the roll free).
        if np.linalg.matrix_rank(window - window.mean(0), tol=spread * 0.05) >= 2:
            return sim
        rotation = mean_rotation([b[:3, :3] @ a[:3, :3].T for a, b in shared])
        return Sim3(sim.scale, rotation, track.mean(0) - sim.scale * rotation @ window.mean(0))
    rotation = mean_rotation([b[:3, :3] @ a[:3, :3].T for a, b in shared])
    return Sim3(1.0, rotation, track.mean(0) - rotation @ window.mean(0))


def fit_turns(shared: Sequence[tuple[np.ndarray, np.ndarray]]) -> Sim3 | None:
    """As `fit`, but the turn always from the shared cameras' orientations, which a
    multi-view model fixes well, and only scale and position from their centres: three
    centres a few centimetres apart, nearly on a line, leave the turn badly fixed."""
    if not shared:
        return None
    rotation = mean_rotation([b[:3, :3] @ a[:3, :3].T for a, b in shared])
    window = np.array([a[:3, 3] for a, _ in shared])
    track = np.array([b[:3, 3] for _, b in shared])
    w, t = window - window.mean(0), track - track.mean(0)
    spread = float(np.linalg.norm(w, axis=1).sum())
    scale = float(np.linalg.norm(t, axis=1).sum()) / spread if spread > 1e-9 else 1.0
    return Sim3(scale, rotation, track.mean(0) - scale * rotation @ window.mean(0))


def mean_rotation(rotations: Sequence[np.ndarray]) -> np.ndarray:
    u, _, vt = np.linalg.svd(np.sum(rotations, axis=0))
    r = u @ vt
    if np.linalg.det(r) < 0:
        u[:, -1] *= -1
        r = u @ vt
    return r


def level(up_world: np.ndarray) -> np.ndarray:
    """The rotation turning a measured up direction onto +Y."""
    a = up_world / np.linalg.norm(up_world)
    b = np.array([0.0, 1.0, 0.0])
    v, c = np.cross(a, b), float(a @ b)
    if c < -0.999999:
        return np.diag([1.0, -1.0, -1.0])
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k / (1 + c)


def camera_up(gravity: Sequence[float], screen_angle: int) -> np.ndarray:
    """Up in protocol camera axes from DeviceMotion's accelerationIncludingGravity.

    At rest the reading points up, in the device's axes (x right, y toward the top of
    the device, z out of the screen). Held upright, the back camera's protocol axes are
    the same; the page's frame turns with the screen, so turn by the screen angle
    (90: turned counter-clockwise, the device's right edge up)."""
    g = np.asarray(gravity, dtype=float)
    a = np.radians(screen_angle)
    turn = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    up = turn @ g
    return up / np.linalg.norm(up)


def metric_scale(model_depth: np.ndarray, metric_depth: np.ndarray) -> float | None:
    """Median metres per model unit over pixels both depths trust."""
    valid = (model_depth > 1e-6) & (metric_depth > 0.05) & (metric_depth < 50)
    valid &= np.isfinite(model_depth) & np.isfinite(metric_depth)
    if valid.sum() < 100:
        return None
    return float(np.median(metric_depth[valid] / model_depth[valid]))


def depth_grid(depth_m: np.ndarray, portrait: bool) -> tuple[int, int, np.ndarray]:
    """Depth in metres onto the protocol grid: u16 axial millimetres, 0 missing."""
    width, height = (GRID[1], GRID[0]) if portrait else GRID
    clean = np.where(np.isfinite(depth_m) & (depth_m > 0), depth_m, 0).astype(np.float32)
    small = cv2.resize(clean, (width, height), interpolation=cv2.INTER_NEAREST)
    mm = np.clip(np.round(small * 1000), 0, 65535).astype(np.uint16)
    return width, height, mm


#: Default pull toward each window's metric depth (see Track.pull).
PULL = 1.0


@dataclass
class Track:
    """The running camera track of one browser sensor, in metres, +Y up."""

    cameras: dict[int, np.ndarray] = field(default_factory=dict)
    scale: float | None = None
    # How far each window's scale moves from the overlap's toward its own metric depth,
    # in log scale: 0 chains it through the overlap (three cameras ~10 cm apart, whose
    # error compounds), 1 takes the depth alone (noisy window to window). In between
    # holds the walk's length the way a complementary filter holds a heading.
    pull: float = PULL
    # Turn from the shared cameras' orientations (fit_turns) instead of their centres.
    turns: bool = True

    def add(
        self,
        stamps: Sequence[int],
        c2w: Sequence[np.ndarray],
        depth: Sequence[np.ndarray],
        *,
        up: np.ndarray | None = None,
        metres: float | None = None,
        anchor: tuple[int, np.ndarray] | None = None,
    ) -> list[tuple[int, np.ndarray, np.ndarray]]:
        """Place one window; return its new cameras (stamp, c2w, depth in metres).

        `up` is gravity's up in each window frame's first camera axes, `metres` the
        window's metres per model unit. A window that shares no camera with the track,
        once the track exists, needs a visually verified camera in that track."""
        if anchor is not None:
            if metres is None:
                return []
            i, prior = anchor
            rotation = prior[:3, :3] @ c2w[i][:3, :3].T
            sim = Sim3(metres, rotation, prior[:3, 3] - metres * rotation @ c2w[i][:3, 3])
        elif not self.cameras:
            if metres is None:
                return []
            rotation = np.eye(3) if up is not None else c2w[0][:3, :3].T
            sim = Sim3(metres, rotation, -metres * rotation @ c2w[0][:3, 3])
            self.scale = metres
        else:
            shared = [(c2w[i], self.cameras[s]) for i, s in enumerate(stamps) if s in self.cameras]
            found = (fit_turns if self.turns else fit)(shared)
            if found is None:
                return []
            sim = found
            if self.pull > 0 and metres is not None and metres > 0:
                # Each window has its own model unit: compare its depth's scale with the
                # overlap's for this window alone, never across windows.
                # A still overlap fixes the turn but gives no baseline for scale.
                scale = metres if sim.scale <= 0 else sim.scale * (metres / sim.scale) ** self.pull
                window = np.array([a[:3, 3] for a, _ in shared]).mean(0)
                track = np.array([b[:3, 3] for _, b in shared]).mean(0)
                sim = Sim3(scale, sim.rotation, track - scale * sim.rotation @ window)
        # Remove tilt about the overlap, never about the scan origin. Preserve
        # yaw and the position of the visually matched camera on a return.
        if up is not None and np.isfinite(up).all() and np.linalg.norm(up) > 0:
            if anchor is not None:
                pivot = c2w[anchor[0]][:3, 3]
            elif self.cameras:
                pivot = np.mean([a[:3, 3] for a, _ in shared], axis=0)
            else:
                pivot = c2w[0][:3, 3]
            correction = level(sim.rotation @ c2w[0][:3, :3] @ up)
            corrected = correction @ sim.rotation
            sim = Sim3(
                sim.scale,
                corrected,
                sim.translation + sim.scale * (sim.rotation - corrected) @ pivot,
            )
        out = []
        for stamp, camera, d in zip(stamps, c2w, depth, strict=True):
            placed = sim.apply(camera)
            if stamp not in self.cameras:
                out.append((stamp, placed, d * sim.scale))
                self.cameras[stamp] = placed
        # Keep only what the next overlap can use.
        for old in sorted(self.cameras)[:-64]:
            del self.cameras[old]
        return out
