"""Offline setup and evaluation, plus an explicitly selected Atlas run."""

import argparse
import asyncio
import json
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from .layout import LAYOUTS, build
from .plan import plan
from .report import previous, summary
from .run import run
from .score import check
from .walk import build_walk, study


def verify(root: Path) -> None:
    names = [n for n in LAYOUTS if not n.startswith("fresh")]
    with ProcessPoolExecutor(4) as workers:
        results = dict(
            zip(names, workers.map(check, [root / "cases" / n for n in names]), strict=True)
        )
    (root / "scorer-check.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    cases = offsets = 0
    for name, report in results.items():
        for test, result in report["cases"].items():
            expected = test if test in ("old", "both", "missing") else "new"
            for item in result["objects"]:
                cases += 1
                if item["verdict"] != expected or (
                    expected == "new" and (item["cm"] is None or item["cm"] >= 2.5)
                ):
                    raise ValueError(f"{name} {test} {item}")
        for row in report["offsets"]:
            offsets += 1
            # Less than half the smallest separation between test offsets.
            if row["cm"] is None or abs(row["cm"] - row["expected"]) >= 2.5:
                raise ValueError(f"{name} offset {row}")
    print(f"{cases} object verdicts and {offsets} offsets passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build")
    commands.add_parser("walk")
    commands.add_parser("study")
    commands.add_parser("check")
    prepare = commands.add_parser("plan")
    prepare.add_argument("--winner", help="test 7 recipe, e.g. strict+pgaps+L8")
    draw = commands.add_parser("run")
    mode = draw.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--paid", action="store_true")
    draw.add_argument("--layout", choices=list(LAYOUTS))
    draw.add_argument("--test", type=int, choices=range(1, 8))
    draw.add_argument("--variant")
    review = commands.add_parser("summary")
    review.add_argument("--dry-run", action="store_true")
    old = commands.add_parser("archive")
    old.add_argument("cases", type=Path)
    for cmd in (old, review):
        cmd.add_argument("--lpips-python", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[4]):
        parser.error("Use an output folder outside the repository")
    root.mkdir(parents=True, exist_ok=True)
    match args.command:
        case "study":
            study(root)
        case "walk":
            with ProcessPoolExecutor(4) as workers:
                list(workers.map(partial(build_walk, root), LAYOUTS))
        case "build":
            with ProcessPoolExecutor(4) as workers:
                list(workers.map(partial(build, root), LAYOUTS))
        case "plan":
            plan(root, args.winner)
        case "check":
            verify(root)
        case "archive":
            previous(root, args.cases, args.lpips_python)
        case "run" | "summary":
            rows = json.loads((root / "plan.json").read_text())
            if args.command == "summary":
                summary(root, rows, args.lpips_python, args.dry_run)
            else:
                for attr in ("test", "layout", "variant"):
                    value = getattr(args, attr)
                    if value is not None:
                        rows = [r for r in rows if r[attr] == value]
                if not rows:
                    parser.error("No matching pictures")
                asyncio.run(run(root, rows, args.dry_run))


if __name__ == "__main__":
    main()
