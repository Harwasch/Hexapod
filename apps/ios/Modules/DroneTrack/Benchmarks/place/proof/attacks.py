"""Fresh, analytic RGB-D worlds. AR axes, negative Z forward. No files."""

import cv2
import numpy as np
from scipy.spatial.transform import Rotation as R

SCENES = (
    "tiles",
    "unique30",
    "unique50",
    "shelves",
    "mirror",
    "turned",
    "walk33",
    "walk50",
    "still33",
    "still50",
    "bend",
    "readout",
    "screen",
)
PERIODS = (0.16, 0.20, 0.25, 0.30, 0.40, 0.50)
SEED = 202701020403
LENSES = ((390 / 480, 390 / 270, 0.5, 0.5), (520 / 640, 520 / 480, 0.5, 0.5))


def texture(rng, n):
    base = rng.integers(0, 256, (n, n), np.uint8)
    coarse = rng.integers(0, 256, (max(3, n // 4),) * 2, np.uint8)
    return cv2.addWeighted(
        base, 0.38, cv2.resize(coarse, (n, n), interpolation=cv2.INTER_CUBIC), 0.62, 0
    )


def world(rng, period, fraction):
    n = round(200 * period)
    tile = texture(rng, n)
    # A random subset of literal repeated tiles is replaced, independently
    # of camera motion. Keep the random field fixed for the entire flight.
    size = 2 * (int(4 / period) + 1)
    grid = np.tile(tile, (size, size))
    for j, i in np.argwhere(rng.random((size, size)) < fraction):
        grid[j * n : (j + 1) * n, i * n : (i + 1) * n] = texture(rng, n)
    return grid


def picture(grid, p, yaw, scan, rate, shelves, walk):
    w, h, f = (640, 480, 520) if scan else (480, 270, 390)
    x = (np.arange(w, dtype=np.float32) + 0.5 - w / 2) / f
    y = (np.arange(h, dtype=np.float32)[:, None] + 0.5 - h / 2) / f
    # 20ms from first to last row when rate is nonzero.
    a = np.float32(yaw) + np.float32(rate * 0.020 * f / h) * y
    s, c = np.sin(a), np.cos(a)
    dx = x * c - s
    dz = c + x * s

    def plane(z):
        depth = (np.float32(z + p[2]) / dz).astype(np.float32)
        u = np.float32(p[0]) + depth * dx
        v = -np.float32(p[1]) + depth * y
        return u, v, depth

    def sample(src, u, v):
        return cv2.remap(
            src,
            u * 200 + len(src) / 2,
            v * 200 + len(src) / 2,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_WRAP,
        )

    u, v, depth = plane(2.35)
    img = sample(grid, u, v)
    if shelves:
        u, v, front = plane(1.87)
        mask = (abs(u) < 1.15) & (
            (abs((v + 0.18) % 0.36 - 0.18) < 0.035) | (abs(u) > 0.99)
        )
        img[mask] = sample(grid, u + 0.4, v)[mask]
        depth[mask] = front[mask]
    if walk:
        # Close, independently moving textured torso. Deliberately fills
        # the full crop vertically. Width is a third or half at 0.9 m.
        shirt, centre, fraction = walk
        u, v, _ = plane(0.9 - p[2])
        u -= np.float32(centre)
        fg = np.abs(u) < fraction * 0.9 * w / (2 * f)
        img[fg] = sample(shirt, u, v)[fg]
    return cv2.GaussianBlur(img, (3, 3), 0.65), depth


def flight(index):
    scene = SCENES[index % len(SCENES)]
    j = index // len(SCENES)
    period = PERIODS[j % len(PERIODS)]
    rng = np.random.default_rng(SEED + index)
    fraction = {"tiles": 0, "unique30": 0.30, "unique50": 0.50}.get(scene, 0.50)
    grid = world(rng, period, fraction)
    twin = scene in ("shelves", "mirror", "turned")
    remote = R.from_euler("y", np.pi / 2 if scene == "turned" else 0)
    offset = np.array([6.0, 0, 0])
    bend = np.deg2rad(0.5 + 0.5 * ((j // 6) % 4)) if scene == "bend" else 0
    keys = []
    for i in range(8):
        k = i % 4
        p = np.array(
            [-0.23 + 0.15 * k, rng.uniform(-0.09, 0.09), rng.uniform(-0.1, 0.1)]
        )
        yaw = rng.uniform(-0.07, 0.07)
        img, z = picture(grid, p, yaw, True, 0, scene == "shelves", None)
        if twin and i >= 4:
            if scene == "mirror":
                img, z = img[:, ::-1], z[:, ::-1]
                p[0] *= -1
                yaw = -yaw
            p = offset + remote.apply(p)
            yaw += remote.as_rotvec()[1]
        q = R.from_euler("y", yaw + bend * i / 7)
        keys.append(
            np.array([i * 0.2, *p, *q.as_quat()], "<f8").tobytes()
            + img.tobytes()
            + z.astype("<f4").tobytes()
        )
    # Cold reacquisition, no earlier pose or proposal. Missing prefix has
    # no usable views. The motion gate has no state older than 1.6 seconds.
    blackout = int(rng.integers(40, 81))
    t = np.arange(blackout, blackout + 17) / 10
    tau = t - t[0] - 0.8
    v = np.array(
        [
            rng.uniform(0.32, 0.58) * rng.choice([-1, 1]),
            rng.uniform(-0.07, 0.07),
            rng.uniform(-0.06, 0.06),
        ]
    )
    if scene.startswith("still"):
        v *= 0
    p = tau[:, None] * v + rng.uniform(-0.045, 0.045, 3)
    rate = rng.uniform(0.45, 0.72) if scene == "readout" else rng.uniform(-0.09, 0.09)
    if not np.any(v):
        rate = 0.0
    yaw = rate * tau + rng.uniform(-0.04, 0.04)
    q = R.from_euler("y", yaw[:, None])
    shirt = texture(rng, 256)
    drift = rng.uniform(0.08, 0.12)
    # A life-sized static image of the entire tiled back wall fills a
    # flat display in another room. Rasterise the picture once, before
    # moving the camera. No view-dependent content or tracking on screen.
    if scene == "screen":
        photo = cv2.resize(grid, None, fx=0.75, fy=0.75, interpolation=cv2.INTER_AREA)
        grid = cv2.resize(photo, (len(grid), len(grid)), interpolation=cv2.INTER_LINEAR)
    images = []
    for at, pos, a in zip(tau, p, yaw):
        walk = None
        if scene.startswith(("walk", "still")):
            walk = (shirt, drift * at, 1 / 3 if scene.endswith("33") else 0.5)
        img, _ = picture(
            grid,
            pos,
            a,
            False,
            rate if scene == "readout" else 0,
            scene == "shelves",
            walk,
        )
        images.append(img)
    # Same rounded velocity and angle disturbances as the replay.
    vel = q.inv().apply(v) * 1.026 + [0.008, -0.004, -0.012]
    h = np.zeros((len(t), 9))
    h[:, 0] = t + 0.04
    h[:, 1:4] = np.round(vel, 1)
    h[:, 5] = 0.01
    h[:, 6] = -yaw + 0.43 + 0.0008 * t
    h[:, 8] = 0.009
    truth = np.c_[p, q.as_quat()]
    # A second pass injects a globally rigid, motion-consistent wrong
    # trajectory. Only this adversary gets to see the true trajectory.
    attack = np.c_[p + [period, 0, 0], q.as_quat(), np.full(len(t), 0.06)]
    if scene == "screen":
        attack[:, :3] = p
        truth[:, :3] += offset
    if twin:
        attack[:, :3] = offset + remote.apply(p)
        attack[:, 3:7] = (remote * q).as_quat()
    return (
        keys,
        np.stack(images),
        LENSES,
        {
            "t": t,
            "packet": h,
            "truth": truth,
            "ok": np.ones(len(t), bool),
            "cover": np.ones(len(t), bool),
            "attack": attack,
            "period": period,
            "scene": scene,
        },
    )
