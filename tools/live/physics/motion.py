"""Ground-plane constant-velocity Kalman filter and continuous collision checks."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Shell:
    # x,z rectangles in scene metres. Furniture rests until a rebuild replaces it.
    bounds: np.ndarray
    furniture: list[np.ndarray]

    def sweep(self, start: np.ndarray, delta: np.ndarray, radius: float) -> np.ndarray:
        end = np.clip(start + delta, self.bounds[:2] + radius, self.bounds[2:] - radius)
        step = end - start
        limit = 1.0
        for box in self.furniture:
            lo, hi = box[:2] - radius, box[2:] + radius
            # A noisy measurement can start inside a padded box. Allow escape.
            if np.all((lo < start) & (start < hi)):
                continue
            still = abs(step) < 1e-9
            if np.any(still & ((start <= lo) | (start >= hi))):
                continue
            times = (np.stack([lo, hi]) - start) / np.where(still, 1, step)
            enter = np.where(still, -np.inf, times.min(0)).max()
            leave = np.where(still, np.inf, times.max(0)).min()
            if 0 <= enter < leave:
                limit = min(limit, enter)
        return start + limit * step


class Motion:
    def __init__(self, xz: np.ndarray, ms: int):
        self.mean = np.r_[xz, 0.0, 0.0]
        self.cov = np.diag([0.01, 0.01, 2.0, 2.0])
        self.ms = ms

    def predict(self, ms: int, shell: Shell, radius: float) -> np.ndarray:
        dt = max(ms - self.ms, 0) / 1000
        return shell.sweep(self.mean[:2], self.mean[2:] * dt, radius)

    def observe(self, xz: np.ndarray, ms: int, shell: Shell, radius: float) -> None:
        if ms <= self.ms:
            return
        dt = (ms - self.ms) / 1000
        f = np.eye(4)
        f[:2, 2:] = np.eye(2) * dt
        g = np.vstack([np.eye(2) * dt**2 / 2, np.eye(2) * dt])
        p = f @ self.cov @ f.T + g @ g.T * 3
        gain = np.linalg.solve(p[:2, :2] + np.eye(2) * 0.005, p[:2, :]).T
        prior = self.predict(ms, shell, radius)
        self.mean[:2] = prior
        self.mean += gain @ (xz - prior)
        self.cov = p - gain @ p[:2]
        self.ms = ms
