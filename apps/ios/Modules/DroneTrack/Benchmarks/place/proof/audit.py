"""Verify every evaluation total against its wrong-frame log and archive the tables."""

import csv
import sys
from collections import defaultdict
from pathlib import Path


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def archive(root, dest, phase):
    summary = root / f"{phase}.csv"
    misses = root / f"{phase}-wrong.csv"
    totals = read(summary)
    cases = read(misses)
    wrong = defaultdict(list)
    grouped = defaultdict(list)
    sim = phase == "sim"
    for row in cases:
        scan, mode, rule = row["scan"], row["mode"], row["rule"]
        scope = ("forced" if mode == "attack" else "natural") if sim else "all"
        wrong[scan, scope, rule].append(row)
        grouped[tuple(v for k, v in row.items() if k != "rule")].append(rule)
    rules = set()
    for row in totals:
        if row["group"] != phase or row["scope"] == "covered":
            continue
        key = row["scan"], row["scope"], row["rule"]
        rules.add(key)
        failures = wrong.pop(key, [])
        assert len(failures) == int(row["wrong"])
        assert len({r["name"] for r in failures}) == int(row["failed"])
        assert sum(int(r["overM"]) for r in failures) == int(row["overM"])
        assert sum(int(row[k]) for k in ["right", "silent", "wrong", "unknown"]) == (
            9282 if sim else 2736
        )
        assert int(row["trials"]) == (546 if sim else 4)
    assert not wrong and len(rules) == (122 if sim else 70)
    print(
        phase,
        len(rules),
        "controls and rules checked,",
        len(cases),
        "wrong entries,",
        len(grouped),
        "unique frame/estimate combinations",
    )
    (dest / summary.name).write_text(summary.read_text())
    if not sim:
        (dest / misses.name).write_text(misses.read_text())
    else:
        with (dest / misses.name).open("w") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow([k for k in cases[0] if k != "rule"] + ["rules"])
            for key, labels in grouped.items():
                writer.writerow([*key, " ".join(labels)])


if __name__ == "__main__":
    root = Path(sys.argv[1])
    dest = Path(__file__).parent / "results"
    dest.mkdir(exist_ok=True)
    for phase in ["check", "sim"]:
        archive(root, dest, phase)
    with (dest / "swaps.csv").open("w") as f:
        tables = sorted(root.glob("swaps-[12]*.csv"))
        assert len(tables) == 4
        for i, path in enumerate(tables):
            rows = path.read_text().splitlines(keepends=True)
            assert len(rows) == 21
            f.writelines(rows[min(i, 1) :])
