"""Report errors and bounds independently for each closed-door replay."""

import csv
import math
from pathlib import Path
from statistics import median
import sys


def summarize(folder, full=False):
    files = sorted(folder.glob("*-*.csv"))
    if full and {p.name for p in files} != {f"{101+i}-{i%5}.csv" for i in range(40)}:
        raise ValueError("Require all forty routes")
    failed = False
    if not files:
        raise ValueError("Empty passage replay")
    misses = []
    all_rows = []
    for path in files:
        with path.open() as fp:
            rows = list(csv.DictReader(fp))
        expected = 300 if rows[0]["route"] == "4" else 150
        if [int(r["n"]) for r in rows] != list(range(expected)) or any(
            f'{r["seed"]}-{r["route"]}' != path.stem for r in rows
        ) or not any(int(r["region"]) for r in rows):
            raise ValueError(f"Incomplete flight {path}")
        for r in rows:
            if int(r["lock"]) and not 0 <= float(r["error"]) <= float(r["bound"]) < math.inf:
                misses.append(r)
        all_rows.extend(rows)
    with (folder / "misses.csv").open("w") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(misses)
    print(folder, len(files), "flights", len(all_rows), "pictures", len(misses), "misses")
    for route in ("original", "0", "1", "2", "3", "4", "all"):
        group = [r for r in all_rows if int(r["region"]) and (
            route == "all" or r["route"] == route or (route == "original" and r["seed"] == "2")
        )]
        fixes = [r for r in group if int(r["lock"])]
        if full and route != "original" and len(fixes) < .90 * len(group):
            failed = True
        if not fixes:
            if group:
                print(route, "no lock", len(group))
            continue
        errors = [float(r["error"]) for r in fixes]
        bounds = [float(r["bound"]) for r in fixes]
        ratios = [x / b for x, b in zip(errors, bounds, strict=True)]
        print(route, len(fixes), len(group), "median error/bound cm",
              round(100 * median(errors), 2), round(100 * median(bounds), 2),
              "bound / error", round(median(bounds) / median(errors), 2),
              "max error / bound", round(max(ratios), 3))
    return failed or bool(misses)


if __name__ == "__main__":
    sys.exit(summarize(Path(sys.argv[1]), "--full" in sys.argv))
