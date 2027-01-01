"""Offline radial coverage of DRONE_DEPTH_LOG records against simulated boxes.

Give each flight directory a boxes.json array of [low, high] XYZ corners.
A site.json with layout 9 selects the simulator property ground plane.
Optional 'capture [time,x,y,z,qx,qy,qz,qw,...]' lines in worker.log allow
separating a change in first surface under registration from a stereo miss.
"""

import csv
import json
from pathlib import Path
import sys

import numpy as np


def intersections(boxes, eye, directions, slope=0):
    """Nearest nonnegative slab intersection, with -1 for an empty ray."""
    delta = boxes[None, :, :, :] - eye
    d = directions[:, None, None, :]
    times = delta / np.where(d == 0, 1, d)
    entry = np.where(d == 0, -np.inf, times).min(axis=2).max(axis=2)
    exit_at = np.where(d == 0, np.inf, times).max(axis=2).min(axis=2)
    outside = (delta[:, :, 0] > 0) | (delta[:, :, 1] < 0)
    parallel_miss = ((directions[:, None, :] == 0) & outside).any(axis=2)
    start = np.maximum(0, entry)
    t = np.where(parallel_miss | (exit_at < start), np.inf, start)
    if slope:
        # Render.swift replaces slab zero with the bounded plane y = slope * x.
        den = slope * directions[:, 0] - directions[:, 1]
        r = (eye[1] - slope * eye[0]) / np.where(den == 0, 1, den)
        point = eye + directions * r[:, None]
        hit = (den != 0) & (r > 0) & (r < 1e4)
        hit &= (np.abs(point[:, [0, 2]]) <= boxes[0, 1, [0, 2]]).all(axis=1)
        t[:, 0] = np.where(hit, r, np.inf)
    first = t.min(axis=1)
    return first, np.where(np.isfinite(first), t.argmin(axis=1), -1)


def cast(boxes, camera, rays, slope=0):
    q = camera["rotation"]
    v = np.asarray(q[:3])
    world = rays + 2 * np.cross(v, q[3] * rays + np.cross(v, rays))
    return intersections(boxes, camera["position"], world, slope)


def classify(distance, error, registered, capture, patch, objects):
    if abs(capture - distance) <= error:
        return "registration"
    # The centre of the 7x7 stencil is sample 24. A different surface
    # within the reported interval could have supplied the disparity.
    other = objects != objects[24]
    if (other & (np.abs(patch - distance) <= error)).any():
        return "foreground" if distance < registered else "background"
    return "junction" if other.any() else "single"


def score(boxes, frame, camera, slope=0):
    w, h, lens = frame["width"], frame["height"], frame["lens"]
    z = np.asarray(frame["metres"], dtype=np.float32)
    j = np.flatnonzero(z > 0)
    rays = np.column_stack((
        ((j % w + .5) / w - lens["cx"]) / lens["fx"],
        (lens["cy"] - (j // w + .5) / h) / lens["fy"],
        -np.ones(len(j)),
    ))
    scale = np.linalg.norm(rays, axis=1)
    measured = z[j] * scale
    errors = 2 * frame["relative"] * measured + frame["bound"]
    registered, ids = cast(boxes, frame["camera"], rays, slope)
    actual, seen = cast(boxes, camera, rays, slope)
    # The simulator supplies 480x270 to the tracker. Compare optical
    # depths in the footprint using the centre's radial conversion.
    offsets = np.array([[x / (480 * lens["fx"]), y / (270 * lens["fy"]), 0]
                        for y in range(-6, 7, 2) for x in range(-6, 7, 2)])
    for i, pixel in enumerate(j):
        x, e = measured[i], errors[i]
        y, c = registered[i] * scale[i], actual[i] * scale[i]
        cause = "covered"
        if abs(x - y) > e:
            t, obj = cast(boxes, camera, rays[i] + offsets, slope)
            cause = classify(x, e, y, c, t * scale[i], obj)
        yield (frame["time"], pixel, x, e, y, c, ids[i], seen[i], cause)


def ground_slope(folder):
    site = folder / "site.json"
    if site.exists() and json.loads(site.read_text()).get("layout") == 9:
        return .032
    return 0


def audit(folder):
    boxes = np.array(json.loads((folder / "boxes.json").read_text()))
    slope = ground_slope(folder)
    captures = {}
    for line in (folder / "worker.log").read_text().splitlines():
        if line.startswith("capture "):
            a = json.loads(line[8:])
            captures[a[0]] = dict(position=a[1:4], rotation=a[4:8])
        elif line.startswith("depth "):
            f = json.loads(line[6:])
            camera = captures[f["time"]] if captures else f["camera"]
            yield from score(boxes, f, camera, slope)


if __name__ == "__main__":
    writer = csv.writer(sys.stdout)
    writer.writerow("flight time pixel range error registered capture box seen cause".split())
    for path in map(Path, sys.argv[1:]):
        for row in audit(path):
            writer.writerow((path.name, *row))
