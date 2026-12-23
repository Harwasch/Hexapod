"""Scene-code API for /job. Only Python's standard library is needed in bubblewrap."""

import json
import math
import re
import struct
from collections.abc import Callable
from pathlib import Path

from agent.photo_patch import Patch

PHOTO_BUDGET = 2_700_000


def valid_box(bounds: list[float]) -> bool:
    return (
        len(bounds) == 6
        and all(map(math.isfinite, bounds))
        and all(bounds[i] < bounds[i + 3] for i in range(3))
    )


def inside(bounds: list[float], point: tuple) -> bool:
    return all(bounds[i] <= point[i] <= bounds[i + 3] for i in range(3))


def point(p: Patch, i: int, mm: int) -> tuple[float, ...]:
    """ARKit camera ray in metres, rotated by the stored unit quaternion."""
    fx, fy, cx, cy = p.k
    norm = math.hypot(*p.pose[3:])
    x, y, z, s = (v / norm for v in p.pose[3:])
    a = ((i % p.w + 0.5) * p.width / p.w - cx) / fx
    b = (cy - (i // p.w + 0.5) * p.height / p.h) / fy
    # v' = v + 2 * (s * cross(q,v) + cross(q,cross(q,v))).
    u, v, t = -y - z * b, z * a + x, x * b - y * a
    ray = (
        a + 2 * (s * u + y * t - z * v),
        b + 2 * (s * v + z * u - x * t),
        -1 + 2 * (s * t + x * v - y * u),
    )
    return tuple(p.pose[j] + mm * ray[j] / 1000 for j in range(3))


def faces(w: int, i: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    a = i + i // (w - 1)
    return (a, a + w, a + 1), (a + 1, a + w, a + w + 1)


def cropped(p: Patch, mask: bytearray) -> bytes:
    """Crop to active cells on a shared depth/RGB boundary. Keep the original texels."""
    cells = [i for i, flags in enumerate(mask) if flags]
    if not cells:
        return b""

    def span(lo: int, hi: int, n: int, pixels: int) -> tuple[int, int]:
        unit = n // math.gcd(n, pixels)
        # With sub-grid RGB, retain neighbours for bilinear filtering.
        pad = math.ceil(n / pixels) if pixels < n else 0
        return max(0, (lo - pad) // unit * unit), min(n, ((hi + 2 + pad + unit - 1) // unit) * unit)

    xs = [i % (p.w - 1) for i in cells]
    x0, x1 = span(min(xs), max(xs), p.w, p.width)
    y0, y1 = span(cells[0] // (p.w - 1), cells[-1] // (p.w - 1), p.h, p.height)
    left, right = x0 * p.width // p.w, x1 * p.width // p.w
    top, bottom = y0 * p.height // p.h, y1 * p.height // p.h
    fx, fy, cx, cy = p.k
    return Patch(
        x1 - x0,
        y1 - y0,
        right - left,
        bottom - top,
        p.pose,
        (fx, fy, cx - left, cy - top),
        [p.depth[j * p.w + i] for j in range(y0, y1) for i in range(x0, x1)],
        bytearray(mask[j * (p.w - 1) + i] for j in range(y0, y1 - 1) for i in range(x0, x1 - 1)),
        b"".join(
            p.rgb[3 * (j * p.width + left) : 3 * (j * p.width + right)] for j in range(top, bottom)
        ),
    ).pack()


def partition(raw: bytes, photo: bool, bounds: list[float]) -> tuple[bytes, bytes]:
    """Keep whole faces, splitting on their world centroids. Never resample the RGB."""
    outside, selected = bytearray(), bytearray()
    if not photo:
        for offset in range(0, len(raw), 48):
            tri = raw[offset : offset + 48]
            center = tuple(
                sum(axis) / 3 for axis in zip(*struct.iter_unpack("<3f4x", tri), strict=True)
            )
            (selected if inside(bounds, center) else outside).extend(tri)
        return bytes(outside), bytes(selected)
    p = Patch.unpack(raw)
    vertices = [point(p, i, d) for i, d in enumerate(p.depth)]
    for i, flags in enumerate(p.mask):
        take = 0
        for bit, indices in zip((1, 2), faces(p.w, i), strict=True):
            if flags & bit:
                center = tuple(sum(vertices[j][k] for j in indices) / 3 for k in range(3))
                if inside(bounds, center):
                    take |= bit
        outside.append(flags ^ take)
        selected.append(take)
    if not any(selected):
        return raw, b""
    return cropped(p, outside), cropped(p, selected)


def active_vertices(p: Patch) -> set[int]:
    active: set[int] = set()
    for i, flags in enumerate(p.mask):
        for bit, indices in zip((1, 2), faces(p.w, i), strict=True):
            if flags & bit:
                active.update(indices)
    return active


def flatten(p: Patch, bounds: list[float]) -> int:
    """Intersect active camera rays with the box midplane, preserving each original UV."""
    axis = min(range(3), key=lambda i: bounds[i + 3] - bounds[i])
    target = (bounds[axis] + bounds[axis + 3]) / 2
    origin = p.pose[axis]
    changed = 0
    for i in active_vertices(p):
        xyz = point(p, i, p.depth[i])
        if not inside(bounds, xyz) or xyz[axis] == origin:
            continue
        mm = round(p.depth[i] * (target - origin) / (xyz[axis] - origin))
        if 150 <= mm <= 10000 and mm != p.depth[i] and inside(bounds, point(p, i, mm)):
            p.depth[i] = mm
            changed += 1
    return changed


def fill(p: Patch, bounds: list[float], radius: int) -> int:
    """Repair bounded holes with agreeing depth on opposite sides. Never undo a cut."""
    if not 1 <= radius <= 16:
        raise ValueError("radius must be 1-16 depth pixels")
    active = active_vertices(p)
    additions = {}
    for i, d in enumerate(p.depth):
        if d:
            continue
        for step, n, limit in ((1, i % p.w, p.w), (p.w, i // p.w, p.h)):
            samples = []
            for direction, span in ((-1, n), (1, limit - n - 1)):
                for offset in range(1, min(radius, span) + 1):
                    j = i + direction * offset * step
                    if p.depth[j]:
                        if j in active:
                            samples.append(p.depth[j])
                        break
            if len(samples) == 2 and abs(samples[0] - samples[1]) < min(samples) * 0.08:
                mm = round(sum(samples) / 2)
                if inside(bounds, point(p, i, mm)):
                    additions[i] = mm
                    break
    for i, mm in additions.items():
        p.depth[i] = mm
    count = 0
    for i in range(len(p.mask)):
        for bit, indices in zip((1, 2), faces(p.w, i), strict=True):
            if not any(j in additions for j in indices) or not all(
                j in additions or j in active for j in indices
            ):
                continue
            z = [p.depth[j] / 1000 for j in indices]
            if max(z) - min(z) < 0.08 * min(z):
                p.mask[i] |= bit
                count += 1
    return count


def select_assets(
    entries: list[dict], limit: int, size: Callable[[str], int], refs: list[str] | None = None
) -> list[tuple[int, dict]]:
    """Choose the same ordered files for a sandbox import and the trusted baseline."""
    selected = list(range(len(entries)))
    if refs:
        selected = [i for i in selected if entries[i]["ref"] in refs]
    elif len(entries) > limit:
        selected = [round(i * (len(entries) - 1) / (limit - 1)) for i in range(limit)]
    full_size = sum(size(entries[i].get("native", entries[i]["file"])) for i in selected)
    result = []
    for i in selected:
        entry = dict(entries[i])
        native = entry.pop("native", None)
        if native and full_size <= PHOTO_BUDGET:
            entry["file"] = native
            entry["size"] = entry["original"]
        result.append((i, entry))
    return result


class Scene:
    """Editable scene.json plus lazy local assets. save() writes in the sandbox only."""

    def __init__(self, rows: list[dict], read: Callable[[str], bytes] | None = None):
        self.rows = rows
        self.read = read or (lambda name: Path(name).read_bytes())
        self.files: dict[str, bytes] = {}

    @classmethod
    def load(cls) -> "Scene":
        return cls(json.loads(Path("scene.json").read_bytes()))

    def data(self, name: str) -> bytes:
        return self.files[name] if name in self.files else self.read(name)

    def save(self) -> None:
        for name, raw in self.files.items():
            Path(name).write_bytes(raw)
        Path("scene.json").write_text(json.dumps(self.rows))

    def add(self, key: str, stage: str, raw: bytes, photo: bool) -> None:
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", key) or any(o["key"] == key for o in self.rows):
            raise ValueError("Use a unique alphanumeric key")
        name = key + (".atx" if photo else ".tri")
        if any(o.get("mesh") == name for o in self.rows):
            raise ValueError("Asset name already in use")
        self.files[name] = raw
        self.rows.append(
            {
                "key": key,
                "name": key,
                "stage": stage,
                "mesh": name,
                "meshFormat": "photo-v1" if photo else "triangles-v1",
            }
        )

    def import_scan(
        self,
        kind: str = "photo",
        key: str = "scan",
        refs: list[str] | None = None,
        bounds: list[float] | None = None,
        folder: Path = Path("/training"),
    ) -> dict:
        """Append immutable training assets. refs selects photo views, splat is a whole-window fit."""
        catalog = json.loads((folder / "index.json").read_bytes())
        if kind not in ("photo", "splat") or (refs and kind != "photo"):
            raise ValueError("Choose photo with optional refs or splat")
        entries = catalog[kind]
        if refs and set(refs) - {e["ref"] for e in entries}:
            raise ValueError("Unknown training photo")
        if bounds is not None and not valid_box(bounds):
            raise ValueError("Invalid bounds")
        added = []
        for i, entry in select_assets(
            entries, catalog["limit"], lambda name: (folder / name).stat().st_size, refs
        ):
            asset_key = f"{key}_{i}"
            raw = (folder / entry["file"]).read_bytes()
            if bounds is not None:
                _, raw = partition(raw, kind == "photo", bounds)
                if not raw:
                    continue
            self.add(asset_key, "shell", raw, kind == "photo")
            added.append(dict(entry, key=asset_key, mesh=self.rows[-1]["mesh"]))
        if not added:
            raise ValueError("No usable training surfaces")
        return {
            "added": added,
            "available": len(entries),
            **({k: catalog[k] for k in ("fitted", "baked")} if kind == "splat" else {}),
        }

    def edit(
        self,
        action: str,
        bounds: list[float],
        key: str = "part",
        source: str = "scan",
        stage: str = "shell",
        color: int | None = None,
        radius: int = 3,
    ) -> dict:
        """cut, erase, replace, extend, flatten or fill in an axis-aligned world box."""
        if (
            not valid_box(bounds)
            or not re.fullmatch("[A-Za-z0-9_-]{1,64}", key)
            or action not in {"cut", "erase", "replace", "extend", "fill", "flatten"}
        ):
            raise ValueError("Invalid edit or box [xmin,ymin,zmin,xmax,ymax,zmax]")
        if action in {"replace", "extend"} and (
            type(color) is not int or not 0 <= color <= 0xFFFFFF
        ):
            raise ValueError("An RGB integer is required")
        changed = 0
        if action != "extend":
            for row in list(self.rows):
                if not (row["key"] == source or row["key"].startswith(source + "_")) or not row.get(
                    "mesh"
                ):
                    continue
                name = row["mesh"]
                raw = self.data(name)
                photo = row.get("meshFormat") == "photo-v1"
                if action in {"fill", "flatten"}:
                    if photo:
                        patch = Patch.unpack(raw)
                        updated = (
                            fill(patch, bounds, radius)
                            if action == "fill"
                            else flatten(patch, bounds)
                        )
                        if updated:
                            self.files[name] = patch.pack()
                            changed += 1
                    continue
                rest, taken = partition(raw, photo, bounds)
                if not taken:
                    continue
                if rest:
                    self.files[name] = rest
                else:
                    self.rows.remove(row)
                if action == "cut":
                    self.add(f"{key}_{changed}", stage, taken, photo)
                changed += 1
            if not changed:
                raise ValueError("No matching geometry or repairable hole")
        if action in {"replace", "extend"}:
            if any(o["key"] == key for o in self.rows):
                raise ValueError("Use a unique key")
            center = [(bounds[i] + bounds[i + 3]) / 2 for i in range(3)]
            size = [bounds[i + 3] - bounds[i] for i in range(3)]
            part = {"pose": [*center, 0, 0, 0, 1], "size": size, "color": color}
            self.rows.append({"key": key, "name": key, "stage": stage, "parts": [part]})
            changed += 1
        return {"changed": changed}
