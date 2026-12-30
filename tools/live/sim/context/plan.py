"""Bind recipes to anonymous Atlas inputs. A repeat is the only cache bypass."""

import hashlib
import json
import re
from dataclasses import replace
from itertools import groupby
from pathlib import Path

import numpy as np

from draw.atlas import _PROMPT, _camera, encode_depth
from draw.build import STRICT_OVERLAP
from draw.contract import ContextPhoto, DrawBundle

from .layout import LAYOUTS
from .walk import extra

DEFAULT = "SSSSLLLL"
TODAY = "S" * 8 + "L" * 8
MODES = ("exact", "estimated", "fit")


def recipes(name: str, winner: str | None) -> list[dict]:
    rows = []

    def add(test: int, recipe: str, depth="fit", repeat=1, variant=None) -> None:
        rows.append(
            {
                "test": test,
                "layout": name,
                "variant": variant or recipe,
                "recipe": recipe,
                "depth": depth,
                "repeat": repeat,
            }
        )

    match name.split("-")[0]:
        case "base":
            if name in ("base-1", "base-2"):
                for repeat in range(1, 5):
                    add(1, DEFAULT, repeat=repeat)
            for order in ("LLLLSSSS", "LSLSLSLS", DEFAULT):
                add(2, order)
            for depth in MODES:
                add(5, "LLLL", depth, variant=depth)
        case "hard":
            for mix in (DEFAULT, "SSLLLL", "gaps", "LLLL", "strict"):
                add(3, mix)
        case "big":
            for order in ("LLLL", "LLLLLLLL", TODAY):
                add(4, order)
        case "earlier":
            for order in ("PPLLLL", "strict+pgaps+L4", "SSPPLLLL", DEFAULT):
                add(6, order)
        case "fresh" if winner:
            add(7, TODAY, variant="today")
            add(7, winner, variant="winner")
            if "pgaps+" in winner and name in ("fresh-4", "fresh-6"):
                add(7, winner.replace("pgaps+", ""), variant="no-earlier")
    return rows


def frame_hash(photo: ContextPhoto) -> str:
    # Lossless RGB PNG has a unique decoded pixel grid. Hash that grid, plus
    # the actual quantized depth payload and its decode range.
    depth, near, far = encode_depth(photo.depth)
    h = hashlib.sha256(photo.rgb)
    h.update(depth)
    h.update(json.dumps([near, far, _camera(photo.camera)]).encode())
    return h.hexdigest()


class Pool:
    def __init__(self, folder: Path):
        self.folder = folder
        self.pool = DrawBundle.load(folder)
        if not self.pool.simulated:
            raise ValueError("Only simulated bundles")
        self.meta = json.loads((folder / "room.json").read_text())
        self.photos = {p.sensor_id: p for p in self.pool.photos}
        self.frames: dict[tuple[str, str], tuple[ContextPhoto, str]] = {}

    def photo(self, key: str) -> ContextPhoto:
        if key not in self.photos:
            walk = DrawBundle.load(self.folder / "walk" / key)
            (photo,) = walk.photos
            if not walk.simulated or photo.source != "scan" or photo.sensor_id != key:
                raise ValueError("Expected simulated walk scan")
            self.photos[key] = photo
        return self.photos[key]

    def order(self, recipe: str) -> list[str]:
        if recipe == "strict":
            recipe = "strict+L4"
        if match := re.fullmatch(r"(strict\+)?(pgaps\+)?L([1-8])", recipe):
            strict, pgaps, count = match.groups()
            live = self.order("L" * int(count))
            with np.load(self.folder / "walk/visibility.npz") as data:
                masks = dict(data)
            earlier = extra(masks, live, "P", 1.0) if pgaps else []
            # An earlier live photo is newer than any scan, so it also rules out stale scans.
            scans = extra(masks, live + earlier, "S", STRICT_OVERLAP) if strict else []
            return scans + earlier + live
        if recipe == "gaps":
            return self.meta["gaps"] + self.meta["L"][:4]
        if not 1 <= len(recipe) <= 16 or not set(recipe) <= set("SLP"):
            raise ValueError("Expected S/L/P letters, gaps, strict or [strict+][pgaps+]LN")
        sources = {k: iter(self.meta[k]) for k in "SLP"}
        try:
            return [next(sources[k]) for k in recipe]
        except StopIteration:
            raise ValueError("Recipe exceeds pool") from None

    def bind(self, row: dict) -> tuple[DrawBundle, str]:
        photos = []
        hashes = []
        for key in self.order(row["recipe"]):
            p = self.photo(key)
            mode = row["depth"] if p.source == "live" else "exact"
            if (key, mode) not in self.frames:
                if mode != "exact":
                    factor = self.meta["scale"][key] if mode == "fit" else 1.0
                    p = replace(
                        p,
                        depth=np.load(self.folder / f"{key}.npy") * factor,
                        depth_source="estimated",
                        depth_scale=factor,
                    )
                self.frames[key, mode] = p, frame_hash(p)
            photo, digest = self.frames[key, mode]
            photos.append(photo)
            hashes.append(digest)
        data = json.dumps([_PROMPT, False, False, _camera(self.pool.target), hashes]).encode()
        return replace(self.pool, photos=photos), hashlib.sha256(data).hexdigest()


def key(row: dict) -> str:
    return f"{row['hash']}-{row['repeat']}"


def plan(root: Path, winner: str | None = None) -> list[dict]:
    rows = []
    for name in LAYOUTS:
        variants = recipes(name, winner)
        if not variants:
            continue
        pool = Pool(root / "cases" / name)
        for row in variants:
            bundle, digest = pool.bind(row)
            rows.append(dict(**row, photos=[p.sensor_id for p in bundle.photos], hash=digest))
    rows.sort(key=lambda r: r["test"])
    counts(rows)
    (root / "plan.json").write_text(json.dumps(rows, indent=2))
    return rows


def counts(rows: list[dict], done: set[str] | None = None) -> None:
    done = done or set()
    used: set[str] = set()
    for test, group in groupby(rows, lambda r: r["test"]):
        ids = {key(r) for r in group}
        print(f"Test {test}   {len(ids)} unique   {len(ids - used - done)} additional")
        used.update(ids)
    additional = len(used - done)
    print(
        f"Total {len(used)} unique   {additional} additional   ${additional * 0.04:.2f}", flush=True
    )
