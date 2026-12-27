"""Temporal denoising for one fixed camera. Keep the newest stationary view only."""

from collections import deque

import cv2
import numpy as np

from register.automatic import preview
from register.solve import gray

WINDOW = 30


class Burst:
    def __init__(self) -> None:
        self.frames: deque[tuple[int, np.ndarray]] = deque(maxlen=WINDOW)
        self.anchor: np.ndarray | None = None
        self.points: np.ndarray | None = None
        self.dirty = False
        self.monochrome = False

    def shifted(self, thumbnail: np.ndarray) -> bool:
        if self.anchor is None or self.anchor.shape != thumbnail.shape:
            return True
        difference = cv2.absdiff(self.anchor, thumbnail)
        if cv2.mean(difference)[0] > 8:
            return True
        if self.points is None:
            return False
        # Check against a stationary anchor so even slow pans eventually reset.
        end, ok, _ = cv2.calcOpticalFlowPyrLK(self.anchor, thumbnail, self.points, None, maxLevel=1)
        if end is None or ok is None or ok.sum() < len(ok) / 2:
            return True
        delta = (end - self.points).reshape(-1, 2)[ok.ravel() > 0]
        return bool(np.median(np.linalg.norm(delta, axis=1)) > 0.35)

    def add(self, rgb: np.ndarray, stamp: int) -> None:
        if self.frames and stamp <= self.frames[-1][0]:
            return
        image = preview(rgb)
        # A near-achromatic stream is a cue for an IR-cut change. Hysteresis
        # avoids resetting on small codec colour fluctuations near the boundary.
        mono = True
        if image.ndim == 3:
            chroma = np.ptp(image[::8, ::8], axis=2)
            mono = bool(np.mean(chroma > (8 if self.monochrome else 4)) < 0.05)
        luma = gray(image) if image.ndim == 3 else image.copy()
        h, w = luma.shape
        small = cv2.resize(luma, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
        if (
            not self.frames
            or stamp - self.frames[-1][0] > 1000
            or self.frames[-1][1].shape != luma.shape
            or mono != self.monochrome
            or self.shifted(small)
        ):
            self.frames.clear()
            self.monochrome = mono
            self.anchor = small
            self.points = cv2.goodFeaturesToTrack(small, 60, 0.02, 6)
        while self.frames and stamp - self.frames[0][0] > 6000:
            self.frames.popleft()
        self.frames.append((stamp, luma))
        self.dirty = True

    def endpoints(self) -> tuple[np.ndarray, ...]:
        """Independent noisy views can recover landmarks missing in the temporal mean."""
        if len(self.frames) < WINDOW:
            return ()
        return self.frames[0][1], self.frames[-1][1]

    def take(self, now: int) -> tuple[np.ndarray, int] | None:
        if not self.dirty or now - self.frames[-1][0] > 3500:
            return None
        self.dirty = False
        # Per-pixel trimmed mean: reject bright and dark transients. Bounded
        # uint16 sum, no stack of floats or past pixels sent to the live view.
        count = len(self.frames)
        last = self.frames[-1][1]
        if count < 3:
            return last, count
        low = high = last
        total = np.zeros_like(last, dtype=np.uint16)
        for _, image in self.frames:
            low, high = cv2.min(low, image), cv2.max(high, image)
            total += image
        total -= low
        total -= high
        return cv2.convertScaleAbs(total, alpha=1 / (count - 2)), count
