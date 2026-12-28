"""Which photos of a tracked scan are worth matching, read from the phone's own cameras.

Sequential matching with loop detection knows nothing about where the photos were taken:
it looks every photo up in a vocabulary tree to find the ones that show the same place.
On a phone scan that lookup is most of the matching time and does not get faster with more
cores (infra/modal/prep_bench.py). ARKit already says where every photo was taken, to a few
centimetres, which is far more than enough to tell which of them look at the same things.
"""

from __future__ import annotations

from typing import Any

import numpy as np

import capture_bundle as bundle

#: Every photo is matched with this many before and after it, whatever the cameras say.
NEIGHBOURS = 5
#: And with up to this many others that see the same things.
OTHERS = 8
#: Two photos see the same things when each keeps this share of the other's view, over
#: all of `DEPTHS_M`: about one of them seen well is enough.
MIN_SHARED = 0.15
#: SIFT stops matching a surface seen from directions further apart than this.
MAX_ANGLE_DEG = 60.0
#: Where the seen surfaces may be: from arm's length to across a yard.
DEPTHS_M = (0.75, 1.5, 3.0, 8.0)
#: Points per depth, across and down the picture.
GRID = (5, 4)


def shared_view(frames: list[dict[str, Any]]) -> np.ndarray:
    """How much of each other's view two photos share, 0 to 1, for every two of them."""
    rotations, translations = zip(
        *(bundle.world_to_camera(bundle.matrix(f["transform"], 4)) for f in frames), strict=True
    )
    turn, shift = np.stack(rotations), np.stack(translations)
    lens = np.stack([bundle.matrix(f["intrinsics"], 3) for f in frames])
    size = np.array([[f["imageWidth"], f["imageHeight"]] for f in frames], dtype=np.float64)
    across, down = GRID
    u, v = np.meshgrid((np.arange(across) + 0.5) / across, (np.arange(down) + 0.5) / down)
    grid = np.stack([u.ravel(), v.ravel()], axis=1)
    seen = np.zeros((len(frames), len(frames)))
    for i in range(len(frames)):
        pixels = np.column_stack([grid * size[i], np.ones(len(grid))])
        rays = pixels @ np.linalg.inv(lens[i]).T
        points = np.concatenate([rays * depth for depth in DEPTHS_M])
        world = (points - shift[i]) @ turn[i]
        local = np.einsum("jab,pb->jpa", turn, world) + shift[:, None]
        ahead = local[..., 2] > 0.1
        depth = np.where(ahead, local[..., 2], 1.0)
        x = local[..., 0] / depth * lens[:, None, 0, 0] + lens[:, None, 0, 2]
        y = local[..., 1] / depth * lens[:, None, 1, 1] + lens[:, None, 1, 2]
        inside = (x >= 0) & (y >= 0) & (x < size[:, None, 0]) & (y < size[:, None, 1])
        seen[i] = (ahead & inside).mean(axis=1)
    forward = turn[:, 2]
    facing = np.clip(forward @ forward.T, -1.0, 1.0)
    both = np.minimum(seen, seen.T) * facing
    both[facing < np.cos(np.radians(MAX_ANGLE_DEG))] = 0.0
    return np.asarray(both)


def tracked_pairs(frames: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """The photos to match, as positions in `frames`, each two once and in order."""
    count = len(frames)
    pairs = {(i, j) for i in range(count) for j in range(i + 1, min(count, i + NEIGHBOURS + 1))}
    shared = shared_view(frames)
    order = np.arange(count)
    for i in range(count):
        score = np.where(np.abs(order - i) > NEIGHBOURS, shared[i], 0.0)
        for _ in range(OTHERS):
            j = int(np.argmax(score))
            if score[j] < MIN_SHARED:
                break
            pairs.add((min(i, j), max(i, j)))
            # The photos right beside this one show the same again. Another visit to the
            # same spot, or a view from the side, ties the scan together better.
            score[max(0, j - 2) : j + 3] = 0.0
    return sorted(pairs)
