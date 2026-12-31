"""Evaluate only the returned view. No object information goes into a bundle."""

from dataclasses import dataclass, replace
from functools import lru_cache
from math import cos, sin
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from draw.contract import TARGET, Camera, DrawBundle, Render, render
from register.mesh import Mesh
from sim.draw import MOVE
from sim.room import BASE, Box, world
from sim.tapo import baseline

from .furnish import textured
from .plan import Pool
from .walk import coverage, unseen_grid

Pair = tuple[Path, Path, Path, list[list[bool]] | None]


def read(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


def changed(truth: np.ndarray, stale: np.ndarray) -> np.ndarray:
    return cv2.dilate(np.any(truth != stale, axis=2).astype("B"), np.ones((25, 25), "B")).astype(
        bool
    )


def drift(truth: np.ndarray, picture: np.ndarray, mask: np.ndarray) -> tuple[float, float]:
    # Window each unchanged tile independently. Median displacement limits
    # the influence of localized redraws or edges crossing the exclusion.
    a, b = [cv2.cvtColor(im, cv2.COLOR_RGB2GRAY).astype("f") for im in (truth, picture)]
    window = cv2.createHanningWindow((256, 240), cv2.CV_32F)
    shifts = []
    for y in range(0, 720, 240):
        for x in range(0, 1280, 256):
            tile = np.s_[y : y + 240, x : x + 256]
            if mask[tile].any():
                continue
            offset, strength = cv2.phaseCorrelate(a[tile].copy(), b[tile].copy(), window)
            shifts.append((strength, offset))
    dx, dy = np.median([v for _, v in sorted(shifts, reverse=True)[:5]], axis=0)
    return float(dx), float(dy)


def feature(rgb: np.ndarray) -> np.ndarray:
    # Weigh chroma more heavily than the simulator's monochrome surface grain.
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype("f")
    ycc[:, :, 0] *= 0.45
    return cv2.GaussianBlur(ycc, (5, 5), 1.1)


def reduced(rgb: np.ndarray) -> np.ndarray:
    return feature(cv2.resize(rgb, (320, 180), interpolation=cv2.INTER_AREA))


def layer(background: Render, front: Render) -> Render:
    take = (front.depth > 0) & ((background.depth == 0) | (front.depth < background.depth))
    return Render(
        np.where(take[:, :, None], front.rgb, background.rgb),
        np.where(take, front.depth, background.depth),
        background.opacity,
    )


@dataclass
class Object:
    name: str
    old: Mesh
    new: Mesh
    centre: np.ndarray
    previous: np.ndarray

    def move(self, x: float, z: float, angle: float, old: bool = False) -> Mesh:
        mesh = self.old if old else self.new
        center = self.previous if old else self.centre
        c, s = cos(angle), sin(angle)
        tri = (
            (mesh.triangles - center) @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]])
            + center
            + [x, 0, z]
        )
        return replace(mesh, triangles=tri)


def objects(
    camera: Camera, seed: int, old: list[Box], new: list[Box], names: list[str], fixed: int = 0
) -> tuple[Render, list[Object]]:
    # The original chair archive uses the unmodified baseline materials.
    before = textured(seed, old) if fixed else baseline(seed, boxes=old)
    after = textured(seed, new) if fixed else baseline(seed, boxes=new)

    def select(mesh: Mesh, key: str | None) -> Mesh:
        labels = [b.name if i >= fixed and b.name in names else None for i, b in enumerate(new)]
        indices = np.repeat([label == key for label in labels], 12)
        return Mesh(mesh.triangles[indices], mesh.uv[indices], mesh.texture)

    background = render(select(after, None), camera)
    items = []
    for name in names:
        centres = [
            np.array(next(b.center for b in boxes[fixed:] if b.name == name))
            for boxes in (new, old)
        ]
        items.append(Object(name, select(before, name), select(after, name), *centres))
    return background, items


class Probe:
    def __init__(self, camera: Camera, background: Render, item: Object):
        self.camera, self.item, self.background = camera, item, background
        self.reference = item.centre
        self.old = render(item.old, camera)
        self.new = render(item.new, camera)
        self.empty = reduced(background.rgb)
        self.templates = [reduced(layer(background, obj).rgb) for obj in (self.new, self.old)]
        self.template = lru_cache(maxsize=640)(self._template)

    def _template(self, x: float, z: float, turn: int, old: bool) -> tuple[tuple, np.ndarray]:
        # Rasterize only the projected bounding rectangle. Compose with the
        # occluding geometry before reducing so thin legs contribute correctly.
        obj = self.item.move(x / 100, z / 100, turn / 100, old)
        uv = self.camera.project(obj.triangles.reshape(-1, 3))[:, :2] / 4
        x0, y0 = np.maximum(0, np.floor(uv.min(0)).astype(int) - 3)
        x1, y1 = np.minimum((320, 180), np.ceil(uv.max(0)).astype(int) + 3)
        area = np.s_[y0:y1, x0:x1]
        if x1 <= x0 or y1 <= y0:
            return area, np.empty(0)
        c = replace(
            self.camera,
            width=int(x1 - x0) * 4,
            height=int(y1 - y0) * 4,
            cx=float(self.camera.cx - 4 * x0),
            cy=float(self.camera.cy - 4 * y0),
        )
        crop = np.s_[4 * y0 : 4 * y1, 4 * x0 : 4 * x1]
        r = render(obj, c)
        back = self.background.depth[crop]
        mask = (r.depth > 0) & ((back == 0) | (r.depth < back))
        rgb = self.background.rgb[crop].copy()
        rgb[mask] = r.rgb[mask]
        return area, feature(
            cv2.resize(rgb, (c.width // 4, c.height // 4), interpolation=cv2.INTER_AREA)
        )

    def locate(self, image: np.ndarray, old: bool) -> float | None:
        def gain(pose: tuple[float, float, int]) -> float:
            area, model = self.template(*pose, old)
            if not model.size:
                return -np.inf
            obs = image[area]
            return float(np.abs(obs - self.empty[area]).sum() - np.abs(obs - model).sum())

        pose: tuple[float, float, int] = (0, 0, 0)
        for step in (12, 6, 3, 1):
            x, z, t = pose
            offsets = range(-48, 49, 12) if step == 12 else range(-2 * step, 2 * step + 1, step)
            pose = max(((x + i, z + j, t) for i in offsets for j in offsets), key=gain)
        for step in (12, 6, 3, 1):
            x, z, t = pose
            t = max((t, t - step * 2, t + step * 2), key=lambda a: gain((x, z, a)))
            pose = max(
                ((x + i, z + j, t) for i in (-step, 0, step) for j in (-step, 0, step)), key=gain
            )
        # The floor axis is foreshortened. Fit half-centimetre samples near
        # the best translation, including the original yaw.
        x, z, t = pose
        pose = max(
            ((x + i / 2, z + j / 2, a) for i in range(-2, 3) for j in range(-6, 7) for a in {0, t}),
            key=gain,
        )
        area, model = self.template(*pose, old)
        if not model.size or gain(pose) <= 0.12 * np.abs(self.empty[area] - model).sum():
            return None
        delta = (self.item.previous if old else self.item.centre) - self.reference
        return round(float(np.hypot(pose[0] + 100 * delta[0], pose[1] + 100 * delta[2])), 2)

    def judge(self, image: np.ndarray) -> dict:
        new, old = self.templates

        def margin(with_item: np.ndarray, other: np.ndarray) -> float:
            # Exclude shared silhouette for the original overlapping chair positions.
            diff = np.abs(with_item - self.empty).sum(2)
            use = (diff > 12) & (np.abs(other - self.empty).sum(2) < 6)
            if not use.any():
                return 0.0
            obs = image[use]
            return float(
                (np.abs(obs - self.empty[use]) - np.abs(obs - with_item[use])).sum()
                / diff[use].sum()
            )

        n, o = margin(new, old), margin(old, new)
        verdict = (
            "unclear"
            if min(abs(n), abs(o)) < 0.12
            else "both"
            if min(n, o) > 0
            else "new"
            if n > 0
            else "old"
            if o > 0
            else "missing"
        )
        error = self.locate(image, verdict == "old")
        return {
            "object": self.item.name,
            "verdict": verdict,
            "cm": error,
            "new_margin": n,
            "old_margin": o,
        }


class Scene:
    def __init__(
        self,
        camera: Camera,
        truth: np.ndarray,
        stale: np.ndarray,
        background: Render,
        items: list[Object],
    ):
        self.truth, self.stale, self.background = truth, stale, background
        self.mask = changed(truth, stale)
        self.probes = []
        for item in items:
            back = background
            for other in items:
                if other is not item:
                    back = layer(back, render(other.new, camera))
            self.probes.append(Probe(camera, back, item))

    @classmethod
    def load(cls, pool: Pool) -> "Scene":
        m = pool.meta

        def boxes(key: str) -> list[Box]:
            return [Box(**b) for b in m["static"]] + [Box(**b) for g in m[key] for b in g]

        c = pool.pool.target
        return cls(
            c,
            read(pool.folder / "truth.png"),
            read(pool.folder / "stale.png"),
            *objects(
                c,
                m["seed"],
                boxes("old"),
                boxes("new"),
                [g[0]["name"] for g in m["new"]],
                len(m["static"]),
            ),
        )

    def score(self, picture: np.ndarray) -> dict:
        dx, dy = drift(self.truth, picture, self.mask)
        aligned = cv2.warpAffine(
            picture,
            np.array([[1, 0, -dx], [0, 1, -dy]], dtype="f"),
            TARGET,
            borderMode=cv2.BORDER_REPLICATE,
        )
        image = reduced(aligned)

        def psnr(mask: np.ndarray | None = None) -> float | None:
            mse = cv2.norm(
                self.truth, picture, cv2.NORM_L2SQR, mask=None if mask is None else mask.astype("B")
            )
            count = self.truth.size if mask is None else mask.sum() * 3
            return float(10 * np.log10(count * 255**2 / mse)) if mse else None

        return {
            "objects": [p.judge(image) for p in self.probes],
            "drift": float(np.hypot(dx, dy)),
            "psnr": psnr(),
            "psnr_changed": psnr(self.mask),
        }


def check(folder: Path) -> dict:
    scene = Scene.load(Pool(folder))
    both = empty = scene.background
    for p in scene.probes:
        both = layer(layer(both, p.old), p.new)
    truth = scene.truth
    jpg = cv2.imencode(".jpg", truth, [cv2.IMWRITE_JPEG_QUALITY, 75])[1]
    cases = {
        "new": truth,
        "old": scene.stale,
        "both": both.rgb,
        "missing": empty.rgb,
        "jpeg": cv2.imdecode(jpg, cv2.IMREAD_COLOR),
        "blur": cv2.GaussianBlur(truth, (7, 7), 1.5),
        "gain": cv2.convertScaleAbs(truth, alpha=1.08),
        "shift": np.roll(truth, 3, axis=1),
        "noise": np.clip(
            truth + np.random.default_rng(10).normal(0, 7, truth.shape), 0, 255
        ).astype("B"),
    }
    report = {name: scene.score(image) for name, image in cases.items()}
    offsets = []
    for p in scene.probes:
        # Walk away from the old centre in the floor plane.
        vector = (p.item.centre - p.item.previous)[[0, 2]]
        vector /= np.linalg.norm(vector)
        for cm in (5, 10, 20, 40):
            x, z = cm * vector / 100
            moved = render(p.item.move(x, z, 0), p.camera)
            image = layer(p.background, moved).rgb
            offsets.append(
                {"object": p.item.name, "expected": cm, "cm": p.judge(reduced(image))["cm"]}
            )
    return {"cases": report, "offsets": offsets}


def archived_picture(path: Path) -> tuple[dict, Pair]:
    folder = path.parent
    name = path.name.removesuffix("-atlas.png")
    bundle = DrawBundle.load(folder / name)
    c = bundle.target
    truth, stale = [folder / f"{name}-{suffix}.png" for suffix in ("truth", "scan3d")]
    events = [{"at": 1, "op": "move", "name": "chair", "delta": MOVE}]
    if name.endswith("-person"):
        events.append(
            {
                "at": 1,
                "op": "walk",
                "duration": 9,
                "start": (0.3, 0, -0.3),
                "velocity": (0.1, 0, 0),
            }
        )
    moved = world(2, events)
    scene = Scene(
        c,
        read(truth),
        read(stale),
        *objects(
            c, 347, BASE if len(BASE) == len(moved) else world(2, events[1:]), moved, ["chair"]
        ),
    )
    if name == "1-first":
        # Stationary control. Keep the old/new labels comparable, but
        # measure its error from the actual (unchanged) centre.
        scene.probes[0].reference = scene.probes[0].item.previous
    cameras = {f"L{i}": p.camera for i, p in enumerate(bundle.photos) if p.source == "live"}
    grid = unseen_grid(coverage(baseline(347, boxes=BASE), c, cameras))
    return scene.score(read(path)), (truth, path, stale, grid)
