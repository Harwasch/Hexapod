"""Internal draw contract. Never send the manifest or its identifiers to a provider."""

from __future__ import annotations

import io
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal, Protocol, get_args

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from register.mesh import Mesh

Axes = Literal["rub", "rdf"]
Model = Literal["atlas", "worldverse"]
SkipReason = Literal[
    "unplaced", "stale", "no_frame", "blurry", "hidden", "over_limit", "no_pose", "aspect_mismatch"
]
ErrorCode = Literal[
    "no_context",
    "no_guide",
    "no_frame",
    "unplaced",
    "invalid_bundle",
    "over_limit",
    "unavailable",
    "rejected",
    "provider_error",
    "invalid_output",
    "timeout",
    "cancelled",
    "internal",
]
TARGET = (1280, 720)
_FLIP = np.diag([1.0, -1.0, -1.0])
# Allow single precision rotation round-off (including matrix products).
_RIGID = 32 * np.finfo(np.float32).eps


def _check(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _number(value: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class Camera:
    """OpenCV RDF c2w in place metres. Pixel (i,j) is centred at (i+.5,j+.5)."""

    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    c2w: np.ndarray

    def __post_init__(self) -> None:
        _check(all(type(n) is int and n > 0 for n in self.size), "invalid size")
        _check(
            all(map(_number, (self.fx, self.fy, self.cx, self.cy))) and min(self.fx, self.fy) > 0,
            "invalid intrinsics",
        )
        m = np.array(self.c2w, dtype=float, copy=True)
        _check(
            m.shape == (4, 4) and np.isfinite(m).all() and np.array_equal(m[3], [0, 0, 0, 1]),
            "invalid c2w",
        )
        r = m[:3, :3]
        _check(
            np.allclose(r.T @ r, np.eye(3), atol=_RIGID, rtol=0) and np.linalg.det(r) > 0,
            "invalid rotation",
        )
        m.flags.writeable = False
        object.__setattr__(self, "c2w", m)

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    @classmethod
    def from_atlas(
        cls,
        position: Sequence[float],
        quaternion: Sequence[float],
        axes: Axes,
        *,
        width: int,
        height: int,
        fx: float,
        fy: float,
        cx: float,
        cy: float,
    ) -> Camera:
        _check(
            axes in get_args(Axes)
            and len(position) == 3
            and len(quaternion) == 4
            and math.isclose(math.hypot(*quaternion), 1, abs_tol=_RIGID),
            "invalid pose",
        )
        m = np.eye(4)
        r = Rotation.from_quat(quaternion).as_matrix()
        m[:3, :3] = r @ _FLIP if axes == "rub" else r
        m[:3, 3] = position
        return cls(width, height, fx, fy, cx, cy, m)

    def to_atlas(self, axes: Axes) -> tuple[list[float], list[float]]:
        """Return position and XYZW quaternion. Only the local basis changes."""
        _check(axes in get_args(Axes), "invalid axes")
        r = self.c2w[:3, :3]
        q = Rotation.from_matrix(r @ _FLIP if axes == "rub" else r).as_quat(canonical=True)
        return self.c2w[:3, 3].tolist(), q.tolist()

    @classmethod
    def from_pose7(
        cls,
        pose: Sequence[float],
        *,
        width: int,
        height: int,
        fx: float,
        fy: float,
        cx: float,
        cy: float,
    ) -> Camera:
        return cls.from_atlas(
            pose[:3], pose[3:], "rub", width=width, height=height, fx=fx, fy=fy, cx=cx, cy=cy
        )

    def to_pose7(self) -> list[float]:
        position, quaternion = self.to_atlas("rub")
        return position + quaternion

    def project(self, xyz: np.ndarray) -> np.ndarray:
        """Place points (...,3) to (u,v,planar depth)."""
        _check(np.shape(xyz)[-1:] == (3,), "expected XYZ")
        p = (np.asarray(xyz) - self.c2w[:3, 3]) @ self.c2w[:3, :3]
        z = p[..., 2]
        _check(np.isfinite(p).all() and (z > 0).all(), "point outside front half-space")
        return np.stack(
            (self.fx * p[..., 0] / z + self.cx, self.fy * p[..., 1] / z + self.cy, z), -1
        )

    def unproject(self, uvz: np.ndarray) -> np.ndarray:
        u, v, z = np.moveaxis(np.asarray(uvz), -1, 0)
        _check(np.isfinite(uvz).all() and (z > 0).all(), "invalid pixel or depth")
        p = np.stack(((u - self.cx) * z / self.fx, (v - self.cy) * z / self.fy, z), -1)
        return p @ self.c2w[:3, :3].T + self.c2w[:3, 3]


def _pixels(camera: Camera, rgb: np.ndarray, depth: np.ndarray) -> None:
    shape = (camera.height, camera.width)
    _check(rgb.dtype == np.uint8 and rgb.shape == (*shape, 3), "invalid RGB")
    _check(
        depth.dtype == np.float32
        and depth.shape == shape
        and np.isfinite(depth).all()
        and (depth >= 0).all(),
        "invalid planar depth",
    )


@dataclass(frozen=True)
class ContextPhoto:
    rgb: np.ndarray
    camera: Camera
    depth: np.ndarray  # planar metres, zero unknown
    source: Literal["live", "scan"]
    sensor_id: str
    captured_at: int  # Unix milliseconds UTC
    offset_ms: int
    depth_source: Literal["sensor", "model3d", "estimated"]
    depth_scale: float = 1.0
    exposure_gain: float = 1.0
    scan_revision: int | None = None


@dataclass(frozen=True)
class Render:
    rgb: np.ndarray
    depth: np.ndarray
    opacity: np.ndarray

    def validate(self, camera: Camera) -> None:
        _pixels(camera, self.rgb, self.depth)
        a = self.opacity
        _check(
            a.dtype == np.float32 and a.shape == self.depth.shape and ((a >= 0) & (a <= 1)).all(),
            "invalid opacity",
        )


@dataclass(frozen=True)
class SkippedSensor:
    sensor_id: str
    reason: SkipReason


@dataclass(frozen=True)
class DrawBundle:
    target: Camera
    photos: Sequence[ContextPhoto]
    instant: int  # Unix milliseconds UTC
    skipped: Sequence[SkippedSensor] = ()
    guide: Render | None = None
    mesh: Mesh | None = None
    simulated: bool = False

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        _check(self.target.size == TARGET, "target must be 1280x720")
        _check(type(self.instant) is int and self.instant >= 0, "invalid instant")
        _check(type(self.simulated) is bool, "invalid simulated flag")
        _check(len(self.photos) > 0, "empty context")
        excluded = {s.sensor_id: s.reason for s in self.skipped}
        _check(
            len(excluded) == len(self.skipped)
            and sum(s.reason == "hidden" for s in self.skipped) <= 1,
            "duplicate skip",
        )
        for s in self.skipped:
            _check(
                isinstance(s.sensor_id, str)
                and s.sensor_id.strip()
                and s.reason in get_args(SkipReason),
                "invalid skip",
            )
        for p in self.photos:
            _check(
                p.camera.size == TARGET and p.camera.fx == p.camera.fy,
                "expected square-pixel 1280x720 context",
            )
            _pixels(p.camera, p.rgb, p.depth)
            _check(
                isinstance(p.sensor_id, str)
                and p.sensor_id.strip()
                and (
                    p.sensor_id not in excluded
                    or (p.source == "scan" and excluded[p.sensor_id] != "hidden")
                ),
                "invalid or excluded sensor",
            )
            _check(
                p.source in ("live", "scan")
                and p.depth_source in ("sensor", "model3d", "estimated"),
                "invalid source",
            )
            _check(
                type(p.captured_at) is int
                and p.captured_at >= 0
                and type(p.offset_ms) is int
                and p.captured_at == self.instant + p.offset_ms,
                "invalid capture time",
            )
            _check(
                all(_number(n) and n > 0 for n in (p.depth_scale, p.exposure_gain)),
                "invalid adjustment",
            )
        if self.guide is not None:
            self.guide.validate(self.target)
        if self.mesh is not None:
            t, uv, tex = self.mesh.triangles, self.mesh.uv, self.mesh.texture
            _check(
                t.ndim == 3
                and t.shape[1:] == (3, 3)
                and uv.shape == (len(t), 3, 2)
                and all(a.dtype.kind == "f" and np.isfinite(a).all() for a in (t, uv))
                and tex.dtype == np.uint8
                and tex.ndim == 3
                and tex.shape[-1] == 3
                and tex.size > 0,
                "invalid mesh",
            )

    def render(self, camera: Camera) -> Render:
        if self.mesh is None:
            raise DrawError("no_guide", billed=False)
        return render(self.mesh, camera)

    def save(self, folder: Path) -> None:
        """JSON for metadata and NPY arrays in one archive, with no executable objects."""
        self.validate()
        folder.mkdir(parents=True, exist_ok=True)
        arrays: dict[str, np.ndarray] = {}

        def pack(obj: Camera | ContextPhoto | Render | Mesh, prefix: str) -> dict:
            result = {}
            for field in fields(obj):
                name = field.name
                value = getattr(obj, name)
                if isinstance(value, Camera):
                    result[name] = pack(value, prefix)
                elif isinstance(value, np.ndarray):
                    arrays[prefix + name] = value
                else:
                    result[name] = value
            return result

        manifest = {
            "version": 1,
            "instant": self.instant,
            "simulated": self.simulated,
            "target": pack(self.target, "target_"),
            "photos": [pack(p, f"photo{i}_") for i, p in enumerate(self.photos)],
            "skipped": [vars(s) for s in self.skipped],
            "guide": self.guide is not None,
            "mesh": self.mesh is not None,
        }
        if self.guide is not None:
            pack(self.guide, "guide_")
        if self.mesh is not None:
            pack(self.mesh, "mesh_")
        np.savez(folder / "arrays.npz", allow_pickle=False, **arrays)
        (folder / "bundle.json").write_text(json.dumps(manifest, allow_nan=False))

    @classmethod
    def load(cls, folder: Path) -> DrawBundle:
        data = json.loads((folder / "bundle.json").read_text())
        _check(data.pop("version") == 1, "unknown bundle version")
        _check(type(data["guide"]) is bool and type(data["mesh"]) is bool, "invalid bundle flags")
        with np.load(folder / "arrays.npz", allow_pickle=False) as a:
            target = Camera(**data.pop("target"), c2w=a["target_c2w"])
            photos = []
            for i, p in enumerate(data.pop("photos")):
                prefix = f"photo{i}_"
                camera = Camera(**p.pop("camera"), c2w=a[prefix + "c2w"])
                photos.append(
                    ContextPhoto(
                        **p, camera=camera, rgb=a[prefix + "rgb"], depth=a[prefix + "depth"]
                    )
                )
            guide = (
                Render(a["guide_rgb"], a["guide_depth"], a["guide_opacity"])
                if data.pop("guide")
                else None
            )
            mesh = (
                Mesh(a["mesh_triangles"], a["mesh_uv"], a["mesh_texture"])
                if data.pop("mesh")
                else None
            )
            skipped = [SkippedSensor(**s) for s in data.pop("skipped")]
            return cls(target, photos, **data, skipped=skipped, guide=guide, mesh=mesh)


@dataclass(frozen=True)
class Picture:
    data: bytes
    width: int
    height: int
    seconds: float
    cost_usd: float
    model_version: str

    def __post_init__(self) -> None:
        _check(
            (self.width, self.height) == TARGET
            and isinstance(self.data, bytes)
            and 0 < len(self.model_version.strip()) <= 160
            and all(_number(n) and n >= 0 for n in (self.seconds, self.cost_usd)),
            "invalid picture metadata",
        )
        with Image.open(io.BytesIO(self.data), formats=["PNG", "JPEG"]) as image:
            _check(
                image.size == TARGET and getattr(image, "n_frames", 1) == 1,
                "invalid picture dimensions",
            )
            image.load()


class DrawError(Exception):
    def __init__(self, code: ErrorCode, *, billed: bool):
        _check(code in get_args(ErrorCode) and type(billed) is bool, "invalid draw error")
        super().__init__(code)
        self.code = code
        self.billed = billed


class Adapter(Protocol):
    name: Model
    max_photos: int

    def estimate_usd(self, bundle: DrawBundle) -> float: ...
    async def draw(self, bundle: DrawBundle) -> Picture: ...


def intrinsics(camera: Camera) -> np.ndarray:
    return np.array([[camera.fx, 0, camera.cx - 0.5], [0, camera.fy, camera.cy - 0.5], [0, 0, 1]])


def render_depth(mesh: Mesh, camera: Camera, measured: np.ndarray | None = None) -> np.ndarray:
    return mesh.depth(np.array(camera.to_pose7()), intrinsics(camera), camera.size, measured)


def render(mesh: Mesh, camera: Camera) -> Render:
    rgb, depth = mesh.render(np.array(camera.to_pose7()), intrinsics(camera), camera.size)
    result = Render(rgb, depth, (depth > 0).astype(np.float32))
    result.validate(camera)
    return result
