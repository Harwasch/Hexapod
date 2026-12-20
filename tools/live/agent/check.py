"""Read-only, paired photo checks. Both renders use exactly the same pixels."""

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from agent.geometry import Frame, Part, rgb
from agent.vision import jpeg


def render(parts: list[Part], f: Frame) -> tuple[np.ndarray, np.ndarray]:
    """Paint visible convex faces far to near, leaving the photo untouched."""
    image = np.zeros_like(f.image)
    mask = np.zeros(image.shape[:2], np.uint8)
    faces = []
    for part in parts:
        for points in part.faces():
            xy, z = f.project(points)
            if z.min() < 0.05:
                continue
            a, b, c = points[:3]
            n = np.cross(b - a, c - a)
            if np.linalg.norm(n) < 1e-12:
                n = np.cross(c - a, points[-1] - a)
            if n @ (f.pose[:3] - a) <= 0:
                continue
            n /= np.linalg.norm(n)
            light = 0.77 + n @ np.array([0.08, 0.23, 0.12])
            color = tuple(np.clip(rgb(part.color) * light, 0, 255).astype(int).tolist())
            faces.append((z.mean(), xy.round().astype("int32"), color))
    for _, poly, tint in sorted(faces, key=lambda face: -face[0]):
        cv2.fillConvexPoly(image, poly, tint)
        cv2.fillConvexPoly(mask, poly, 1)
    return image, mask


@dataclass
class Verdict:
    before: float
    after: float
    evidence: list[dict[str, Any]]

    @property
    def accepted(self) -> bool:
        return bool(self.evidence) and self.after >= self.before and self.after >= 0.6

    @property
    def kept(self) -> float:
        return self.after if self.accepted else self.before


def check(original: list[Part], proposal: list[Part], held: list[Frame]) -> Verdict:
    previous = []
    scores = []
    evidence = []
    for f in held[:8]:
        old, a = render(original, f)
        new, b = render(proposal, f)
        union = a | b
        if union.sum() < 24:
            continue
        # Estimate the gap colour from the surrounding ring, identical for
        # both hypotheses. A missing proposal cannot win by leaving the view.
        fringe = cv2.dilate(union, np.ones((9, 9), np.uint8)) > union
        if not fringe.any():
            continue
        background = np.median(f.image[fringe], axis=0)
        pixels = union.astype(bool)
        target = f.image[pixels].astype(float)

        pair = []
        for image, mask in ((old, a), (new, b)):
            prediction = np.where(mask[pixels, None], image[pixels], background)
            pair.append(float(1 - np.abs(prediction - target).mean() / 255))
        previous.append(pair[0])
        scores.append(pair[1] if b.any() else 0.0)
        x, y, w, h = cv2.boundingRect(union)
        pad = max(w, h) // 6
        crop = f.image[max(y - pad, 0) : y + h + pad, max(x - pad, 0) : x + w + pad]
        scale = 144 / max(crop.shape[:2])
        thumb = cv2.resize(
            crop, (max(1, int(crop.shape[1] * scale)), max(1, int(crop.shape[0] * scale)))
        )
        evidence.append({"frame": f.ref, "score": scores[-1], "jpeg": jpeg(thumb)})
    if not scores:
        return Verdict(0, 0, [])
    return Verdict(float(np.mean(previous)), float(np.mean(scores)), evidence)
