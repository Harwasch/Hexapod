"""Layout-paired results. Keep the independent unit (room) visible."""

import json
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path
from statistics import median

import numpy as np

from .layout import LAYOUTS
from .plan import Pool, key
from .score import Pair, Scene, archived_picture, read
from .sheets import sheet
from .walk import unseen_grid

VERDICTS = ("new", "old", "both", "missing", "unclear")
METRICS = ("psnr", "psnr_changed", "lpips", "lpips_changed", "lpips_unseen", "drift")
COLUMNS = (*VERDICTS, "cm", *METRICS)


def perceptual(python: Path, results: dict, pairs: list[Pair]) -> None:
    if not pairs:
        return
    data = subprocess.check_output(
        [python, Path(__file__).with_name("perceptual.py")],
        input=json.dumps(pairs, default=str).encode(),
    )
    for row, metrics in zip(results.values(), json.loads(data), strict=True):
        row.update(metrics)


def previous(root: Path, folder: Path, python: Path) -> None:
    paths = {p.name.removesuffix("-atlas.png"): p for p in sorted(folder.glob("*-atlas.png"))}
    cases = {name: p for name, p in paths.items() if (folder / name / "bundle.json").exists()}
    rows = {}
    pairs = []
    with ProcessPoolExecutor(4) as workers:
        for name, (row, pair) in zip(
            cases, workers.map(archived_picture, cases.values()), strict=True
        ):
            rows[name] = row
            pairs.append(pair)
    perceptual(python, rows, pairs)
    (root / "archive.json").write_text(json.dumps(rows, indent=2, allow_nan=False))
    for name, r in rows.items():
        item = r["objects"][0]
        print(name, item["verdict"], item["cm"])


def aggregate(group: list[dict]) -> dict:
    objects = [o for r in group for o in r["objects"]]
    counts = Counter(o["verdict"] for o in objects)

    def mid(values: list) -> float | None:
        valid = [v for v in values if v is not None]
        return median(valid) if valid else None

    return {
        "layouts": len({r["layout"] for r in group}),
        "pictures": len(group),
        **{k: counts[k] for k in VERDICTS},
        "cm": mid([o["cm"] for o in objects]),
        **{k: mid([r[k] for r in group]) for k in METRICS},
    }


def table(rows: list[dict]) -> dict:
    paired = {}
    spread = {}
    for name in sorted({r["layout"] for r in rows}):
        local = [aggregate([r]) for r in rows if r["layout"] == name]
        labels = [r["variant"] for r in rows if r["layout"] == name]
        if len(set(labels)) == 1 and len(local) > 1:
            spread[name] = {
                k: max(values) - min(values)
                if (values := [v[k] for v in local if v[k] is not None])
                else None
                for k in COLUMNS
            }
        else:
            paired[name] = {
                f"{b} minus {a}": {
                    k: y[k] - x[k] if None not in (x[k], y[k]) else None for k in COLUMNS
                }
                for (a, x), (b, y) in combinations(zip(labels, local, strict=True), 2)
            }
    variants = {
        v: aggregate([r for r in rows if r["variant"] == v])
        for v in dict.fromkeys(r["variant"] for r in rows)
    }
    print("variant layouts pictures", *COLUMNS)
    for label, totals in variants.items():
        print(label, *["-" if v is None else round(v, 4) for v in totals.values()])
    return {"table": variants, "paired": paired, "repeat_range": spread}


def summary(root: Path, rows: list[dict], python: Path, dry: bool) -> None:
    output = root / "dry" if dry else root
    results: dict[str, dict] = {}
    pairs = []
    for name in LAYOUTS:
        local = [r for r in rows if r["layout"] == name]
        if not local:
            continue
        folder = root / "cases" / name
        pool = Pool(folder)
        sheet(pool, local, output, output / f"{name}.jpg")
        with np.load(folder / "walk/visibility.npz") as masks:
            grid = unseen_grid({k: masks[k] for k in ["valid", *pool.meta["L"]]})
        scene = None
        for row in local:
            path = output / f"{key(row)}.png"
            if not path.exists() or key(row) in results:
                continue
            if scene is None:
                scene = Scene.load(pool)
            results[key(row)] = scene.score(read(path))
            pairs.append((folder / "truth.png", path, folder / "stale.png", grid))
    perceptual(python, results, pairs)
    tests = defaultdict(list)
    for row in rows:
        if key(row) in results:
            tests[row["test"]].append(row | results[key(row)])
    report = {}
    for number, group in tests.items():
        print("Test", number)
        report[number] = table(group) | {"pictures": group}
    (output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False))
