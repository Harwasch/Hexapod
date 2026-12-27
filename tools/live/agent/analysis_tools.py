"""Training-only perception and fitting. All points are in the v1 place frame."""

import base64
import re
from collections.abc import Callable

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from agent.evidence import Row
from agent.geometry import Frame, Part, packed
from agent.rendering import asset, photo
from buildup.geometry import Cloud, fit
from buildup.geometry import Frame as Patch

#: Optional object hints for the live-camera and robot threads (the API's ObjectModel).
MATERIALS = {"wood", "metal", "fabric", "soil", "stone", "glass", "plastic", "other"}
HINGES = {"left", "right", "top"}


def hints(obj: Row) -> Row:
    """The object's `class`, `movable`, `material` and `hinge`, checked; absent is unknown."""
    kind, movable = obj.get("class"), obj.get("movable")
    material, hinge = obj.get("material"), obj.get("hinge")
    if (
        (kind is not None and (not isinstance(kind, str) or not 0 < len(kind.strip()) <= 160))
        or (movable is not None and type(movable) is not bool)
        or (material is not None and material not in MATERIALS)
        or (hinge is not None and hinge not in HINGES)
    ):
        raise ValueError("invalid object hints")
    out = {"class": kind, "movable": movable, "material": material, "hinge": hinge}
    return {k: v for k, v in out.items() if v is not None}


def validate(objects: list[Row], read: Callable[[str], bytes] | None = None) -> list[Row]:
    if not 1 <= len(objects) <= 64 or len({o["key"] for o in objects}) != len(objects):
        raise ValueError("expected 1-64 unique objects")
    result = []
    total = 0
    for obj in objects:
        encoded = obj.get("meshBase64")
        kind = obj.get("meshFormat", "triangles-v1")
        if "mesh" in obj:
            if not read or encoded is not None:
                raise ValueError("Expected one sandbox asset")
            encoded = base64.b64encode(read(obj["mesh"])).decode()
        if encoded is None and kind != "triangles-v1":
            raise ValueError("Missing photo asset")
        if encoded is not None:
            total += len(encoded)
            if total > 4_194_304 or len(encoded) > 1_400_000:
                raise ValueError("Oversized model")
            surface = asset(dict(obj, meshBase64=encoded))
            points = surface.vertices[np.unique(surface.faces)]
            xyz = points[:, :3]
            if surface.texture is None:
                colors = points[:, 3:] * 255
            else:
                h, w = surface.texture.shape[:2]
                x, y = (points[:, 3:5] * [w, h]).astype(int).T
                colors = surface.texture[y, x]
            proxy = Part(
                (xyz.min(0) + xyz.max(0)) / 2,
                np.maximum(np.ptp(xyz, axis=0), 0.001),
                np.eye(3),
                packed(colors.mean(0)),
            )
            obj = {**obj, "parts": [proxy.data()]}
        if (
            not re.fullmatch("[a-zA-Z0-9_-]{1,64}", obj["key"])
            or obj["stage"] not in {"shell", "big", "small", "movers"}
            or not isinstance(obj["name"], str)
            or not 0 < len(obj["name"].strip()) <= 160
            or not 1 <= len(obj["parts"]) <= 100
        ):
            raise ValueError("invalid object")
        parts = []
        for item in obj["parts"]:
            pose, size, color = item["pose"], item["size"], item["color"]
            if (
                np.shape(pose) != (7,)
                or np.shape(size) != (3,)
                or not np.isfinite(pose + size).all()
                or min(size) <= 0
                or not 0 <= color <= 0xFFFFFF
                or type(color) is not int
            ):
                raise ValueError("invalid part")
            parts.append(Part.load(item))
        vertices = np.vstack([p.vertices for p in parts])
        result.append(
            {
                "meshBase64": encoded,
                "meshFormat": kind,
                "key": obj["key"],
                "stage": obj["stage"],
                "name": obj["name"],
                "parts": [p.data() for p in parts],
                "bounds": [*vertices.min(0).tolist(), *vertices.max(0).tolist()],
                **hints(obj),
            }
        )
    return result


def training_cloud(frames: list[Frame]) -> Cloud:
    samples = []
    for f in frames:
        w, h = f.image.shape[1::-1]
        if f.depth is not None:
            samples.append(
                Patch(
                    f.ref, 0, np.asarray(f.pose), np.divide(f.k, [w, h, w, h]), f.depth, f.image
                ).samples()
            )
    return fit(samples)


def splat(frames: list[Frame]) -> bytes:
    return training_cloud(frames).spz()


def mesh(f: Frame) -> Row:
    geometry = photo(f)
    return {
        "xyz": geometry.vertices[:, :3].tolist(),
        "uv": geometry.vertices[:, 3:5].tolist(),
        "triangles": geometry.faces.tolist(),
    }


def png(data: np.ndarray) -> str:
    return base64.b64encode(cv2.imencode(".png", data)[1]).decode()


def perceive(kind: str, f: Frame, other: Frame | None = None) -> Row:
    if f.depth is None:
        raise ValueError("need axial depth")
    if kind == "match" and other:
        orb = cv2.ORB.create(1000)
        a, x = orb.detectAndCompute(f.image, None)
        b, y = orb.detectAndCompute(other.image, None)
        if x is None or y is None:
            return {"matches": []}
        matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(x, y)
        return {
            "matches": [
                [a[m.queryIdx].pt, b[m.trainIdx].pt]
                for m in sorted(matches, key=lambda m: m.distance)[:100]
            ]
        }
    if kind == "normals":
        grid = photo(f).vertices[:, :3].reshape((*f.depth.shape, 3))
        dy, dx = np.gradient(grid, axis=(0, 1))
        normals = np.cross(dy, dx)
        normals /= np.maximum(1e-12, np.linalg.norm(normals, axis=2, keepdims=True))
        normals[f.depth == 0] = 0
        return {"normals": normals.tolist()}
    if kind == "depth":
        return {"depthMm": png(f.depth)}
    if kind in ("detect", "segment"):
        # Geometric foreground proposals, not inferred semantic labels.
        rows = []
        contours, _ = cv2.findContours(
            cv2.Canny(f.image, 60, 120), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:32]:
            if cv2.contourArea(c) < 24:
                break
            rows.append(
                {
                    "box": cv2.boundingRect(c),
                    "polygon": cv2.approxPolyDP(c, 2, True).reshape(-1, 2).tolist()
                    if kind == "segment"
                    else [],
                }
            )
        return {"regions": rows}
    raise ValueError("unknown operation or missing second frame")


def solve(kind: str, f: Frame, observations: Row) -> Row:
    if kind == "pose":
        fx, fy, cx, cy = f.k
        camera = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], float)
        found, r, t, inliers = cv2.solvePnPRansac(
            np.asarray(observations["xyz"], float),
            np.asarray(observations["pixels"], float),
            camera,
            None,
        )
        if not found:
            raise ValueError("pose not constrained")
        basis = cv2.Rodrigues(r)[0].T
        q = Rotation.from_matrix(basis * [1, -1, -1]).as_quat()
        return {"pose": [*(-basis @ t.ravel()).tolist(), *q.tolist()], "inliers": len(inliers)}
    xy = np.asarray(observations["pixels"], int)
    if (xy < 0).any() or (xy >= f.image.shape[1::-1]).any():
        raise ValueError("out of frame")
    samples = f.image[xy[:, 1], xy[:, 0]].astype(float)
    if kind == "material":
        return {"color": packed(np.median(samples, axis=0))}
    if kind == "light":
        design = np.column_stack((np.ones(len(samples)), observations["normals"]))
        light, _, rank, _ = np.linalg.lstsq(design, samples / 255, rcond=None)
        if rank != 4:
            raise ValueError("light not constrained")
        return {"ambient": light[0].tolist(), "directionalRGB": light[1:].tolist()}
    raise ValueError("unknown fit")


def check_motion(predictions: list[Row], frames: dict[str, Frame]) -> Row:
    """Compare script predictions to observed axial depths at the same instants."""
    errors = []
    for row in predictions:
        f = frames[row["frame"]]
        xy, z = f.project(np.array([row["xyz"]], float))
        if f.depth is None or z[0] <= 0:
            raise ValueError("missing depth or point behind camera")
        unit = xy[0] / f.image.shape[1::-1]
        if not ((unit >= 0) & (unit < 1)).all():
            raise ValueError("off screen")
        x, y = (unit * f.depth.shape[::-1]).astype(int)
        if not f.depth[y, x]:
            raise ValueError("no measurement")
        errors.append(float(abs(f.depth[y, x] - z[0] * 1000)))
    if not errors:
        raise ValueError("no predictions")
    return {"depthMm": errors, "meanMm": float(np.mean(errors))}
