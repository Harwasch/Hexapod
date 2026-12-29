"""Rank all phone photos with small binary descriptors, before loading full views."""

import cv2
import numpy as np

from register.automatic import camera_mask, preview
from register.solve import gray


def describe(image: np.ndarray, *, tapo: bool = False) -> np.ndarray:
    small = preview(image)
    luma = gray(small) if small.ndim == 3 else small
    _, desc = cv2.ORB.create(nfeatures=384, fastThreshold=10).detectAndCompute(
        luma, camera_mask(luma, tapo)
    )
    return desc if desc is not None else np.empty((0, 32), np.uint8)


def shortlist(index: dict[int, np.ndarray], image: np.ndarray) -> list[int]:
    if len(index) <= 12:
        return list(index)
    query = describe(image, tapo=True)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

    def votes(key: int) -> float:
        if len(query) < 2 or not len(index[key]):
            return 0.0
        scores: dict[int, float] = {}
        for first, second in matcher.knnMatch(index[key], query, k=2):
            margin = 0.9 * second.distance - first.distance
            scores[first.trainIdx] = max(scores.get(first.trainIdx, 0.0), margin)
        return sum(scores.values())

    # Preserve scan order when scores tie and spread out uninformative views.
    keys = list(index)
    uniform = {keys[i] for i in np.linspace(0, len(keys) - 1, 12, dtype=int)}
    return sorted(keys, key=lambda k: (-votes(k), k not in uniform))[:12]
