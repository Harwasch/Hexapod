"""Summarise a complete run. One vote per position, never per pixel or exposure."""

import csv
import sys
from pathlib import Path

NAMES = ["Pole 35", "Leg 35", "Cord 10", "Cord 8", "Shelf 18", "Glass", "Mirror", "Empty", "Board"]
DISTANCES = (0.5, 1, 2, 3)
SHADES = (0, 5, 10, 20, 165)


def report(path: Path, n: int) -> None:
    groups: dict[tuple[int, float, int, int], dict[int, dict[str, int]]] = {}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            obj, phase, shade, side = (
                int(float(row[k])) for k in ("item", "phase", "shade", "side")
            )
            key = obj, float(row["distance"]), shade, side
            group = groups.setdefault(key, {})
            assert phase not in group and 0 <= phase < n
            assert row["trace"] in (("SSSF", "?FFF") if obj < 4 else ("S", "?"))
            data = {
                k: int(float(row[k]) > 0)
                for k in ("published", "stereo", "point", "spot", "wide", "depth")
            }
            data["edge"] = int(float(row["profile"]) >= 2)
            data["mesh"] = int(row["trace"].startswith("S"))
            group[phase] = data
    assert len(groups) == 4 * (7 * 10 + 2)
    assert all(len(g) == n for g in groups.values())

    def total(obj: int, metric: str) -> int:
        return sum(r[metric] for k, g in groups.items() if k[0] == obj for r in g.values())

    def pair(obj: int, d: float, metric: str) -> str:
        return "/".join(
            "".join(
                str(sum(r[metric] for r in groups[obj, d, shade, side].values()))
                for shade in SHADES
            )
            for side in (0, 1)
        )

    lines = [
        "| Object mm | m | Picture edge | Stereo | Depth | Blocked |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for obj in range(7):
        for d in DISTANCES:
            columns = [
                "—" if metric == "edge" and obj >= 5 else pair(obj, d, metric)
                for metric in ("edge", "stereo", "depth", "mesh")
            ]
            lines.append("| " + " | ".join([NAMES[obj], str(d), *columns]) + " |")
    table = "\n".join(lines) + "\n"
    print(table)
    for obj, name in enumerate(NAMES):
        print(name, {metric: total(obj, metric) for metric in groups[0, 1, 0, 0][0]})
    assert total(7, "depth") == total(7, "mesh") == 0
    assert total(8, "stereo") > 0, "The textured foreground control never registered"
    assert total(7, "published") > 0, "No stereo background"
    assert total(0, "edge") > 0 and total(0, "mesh") > 0
    erased = sum(total(i, "mesh") for i in range(4))
    print(f"{erased} initially solid cells reopened on the third observation")
    path.with_suffix(".md").write_text(table)
    # Report even failed experiments. Missing a broad board is a real failure.
    depth, blocked = total(8, "depth"), total(8, "mesh")
    if depth != 4 * n or blocked != 4 * n:
        sys.exit(f"FAIL: board centre, depth {depth}/{4 * n}, blocked {blocked}/{4 * n}")


if __name__ == "__main__":
    report(Path(sys.argv[1]), int(sys.argv[2]))
