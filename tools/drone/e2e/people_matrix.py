"""Cloud CPU baseline for simulated people. Compile once and retain every failed flight."""

import argparse
import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice
import batch
import exits


def baseline(out, scenarios, keys):
    lines = [
        "# Simulated encounters",
        "",
        "Counts are flights. A pixel means at least one person pixel in an airborne exposure. Missing checks give no false-alarm measurement.",
        "",
        "| Scenario | Records | Launched | Pixel | Detected | Contacts | Walked into stopped | Occupied free | Spin points | Solid at end | False alarms |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    incomplete = False
    broken = []
    for case in scenarios:
        rows = []
        launched = 0
        for key in keys:
            folder = out / case / key.replace(":", "-")
            score = folder / "encounter.json"
            result = folder / "outcome.json"
            if why := exits.invalid(folder):
                broken.append(f"- {case} {folder.name} · {why}")
            elif score.exists() and result.exists():
                rows.append(json.loads(score.read_text()))
                launched += json.loads(result.read_text()).get("launch") is not None
        if len(rows) != len(keys):
            incomplete = True
        alarms = "—"
        if case == "empty" and rows and all(r["checks"] for r in rows):
            alarms = str(sum(r["falseAlarms"] for r in rows))
        counts = [
            sum(bool(r[field]) for r in rows)
            for field in (
                "contact",
                "walkedIntoStopped",
                "freeCells",
                "spinVertices",
                "solidAtEnd",
            )
        ]
        lines.append(
            f"| [{case}]({case}/summary.md) | {len(rows)}/{len(keys)} | {launched} | "
            f"{sum(r['airborneVisible'] is not None for r in rows)} | "
            f"{sum(r['seen'] != 'never' for r in rows)} | "
            + " | ".join(map(str, counts))
            + f" | {alarms} |"
        )
    if incomplete:
        lines += ["", "Records incomplete. Check worker logs and rerun missing cases."]
    if broken:
        lines += ["", "INVALID flights, left out of every count:", "", *broken]
    (out / "baseline.md").write_text(position_notice.markdown("\n".join(lines)) + "\n")
    return incomplete


def compare_off(before, after):
    def files(folder):
        # Foundation can log a timestamp and process ID even with no flight events.
        return {p.name for p in folder.iterdir() if p.name != "worker.log"}

    if files(before) != files(after) or not {
        "ticks.jsonl",
        "veto.jsonl",
        "outcome.json",
    } <= files(after):
        raise ValueError("Different or missing control files")
    if json.loads((after / "outcome.json").read_text()).get("launch") is None:
        raise ValueError("Control never took off")
    exits.check(before)
    exits.check(after)
    hashes = {}
    for name in sorted(files(before)):
        data = (before / name).read_bytes()
        if data != (after / name).read_bytes():
            raise ValueError(f"People off changed {name}")
        hashes[name] = hashlib.sha256(data).hexdigest()
    return hashes


def control(out, refs):
    original = out / "original"
    batch.compile_pilot(original, dict(refs, S=batch.THIN_SIMULATOR), None, "own")
    before, after = [
        batch.fly(
            folder, "home:5", 4, "realistic", scan_person="follow", land_person="yes:4"
        )
        for folder in (original, out)
    ]
    hashes = compare_off(before, after)
    (out / "off-sha256.json").write_text(json.dumps(hashes, indent=2))
    print(f"People off · {len(hashes)} identical flight files")


def run(out, jobs, seconds, check_off=False):
    refs = {
        "A": "1d917cd54",
        "C": "165ab6ec4",
        "G": "f66b93ba7",
        "S": batch.PEOPLE_SIMULATOR,
        "ground": "829b2b1cb",
    }
    batch.compile_pilot(out, refs, None, "own")
    failed = False
    if check_off:
        try:
            control(out, refs)
        except (ValueError, OSError) as exc:
            # A grounded prefix or changed trace must fail the gate without
            # erasing the rest of the baseline.
            print(f"People off comparison failed: {exc}", flush=True)
            failed = True
    keys = [f"home:{i}" for i in range(1, 17)]
    with ThreadPoolExecutor(jobs) as pool:
        for case in batch.SCENARIOS:
            dst = out / case
            dst.mkdir(exist_ok=True)
            for file in ("refs.json", "walls.json", "pilot"):
                if (dst / file).exists():
                    if (dst / file).read_bytes() != (out / file).read_bytes():
                        raise ValueError(f"Different {file} at {dst}")
                else:
                    shutil.copy2(out / file, dst / file)
            futures = [
                pool.submit(
                    batch.fly,
                    dst,
                    key,
                    seconds,
                    "realistic",
                    people=case,
                    scan_person="follow",
                    land_person="yes:4",
                )
                for key in keys
            ]
            for future in futures:
                future.result()
            failed |= batch.report(dst, keys, 0.5)
            incomplete = baseline(out, batch.SCENARIOS, keys)
    return failed or incomplete


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument(
        "--check-off",
        action="store_true",
        help="Also build the previous simulator and require an identical airborne prefix.",
    )
    parser.add_argument("--seconds", type=int, default=750)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 750:
        parser.error("Invalid duration")
    raise SystemExit(run(args.out.resolve(), args.jobs, args.seconds, args.check_off))
