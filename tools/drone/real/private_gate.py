"""Offline private gate. The public stream has one writer, with numeric leaves only."""

import argparse
import csv
import json
import os
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUEUE = Path.home() / ".cache/drone-scan/bin/compile"
sys.path.insert(0, str(HERE))


DEFAULT_TRACKER = "f1ab79924"


def tracker_commit(ref):
    """Accept only a trusted local commit ID. Never send a private path to git."""
    import compose

    require(re.fullmatch("[0-9a-fA-F]{8,40}", ref))
    digest = compose.resolve(ref)
    require(digest.startswith(ref.lower()))
    return digest


def require(ok):
    if not ok:
        raise ValueError()


# Fixed schema for the one-hot per-picture checks. Do not copy text
# from a diagnostic, an exception, or any recording field into a report.
CHECKS = (
    "speed",
    "light-periodic-repeat",
    "frozen",
    "drift",
    "no-supported-fit",
    "step-turn",
    "refind",
    "confirm",
    "upright",
    "ephemeral",
    "support-quality",
    "spread-quality",
    "uncertainty-quality",
    "quality",
    "post-fit",
    "scan-refused",
    "candidate",
)


def budget(work):
    require(shutil.disk_usage(work).free >= 21_500_000_000)
    require(sum(f.lstat().st_blocks * 512 for f in work.rglob("*")) < 1_900_000_000)


def workspace(path):
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    require(
        stat.S_ISDIR(st.st_mode)
        and st.st_uid == os.getuid()
        and not any(path.iterdir())
    )
    path.chmod(0o700)
    work = path / ".replay"
    work.mkdir(mode=0o700)
    tempfile.tempdir = os.environ["TMPDIR"] = str(work)
    return work


def inventory(path):
    require(
        path.is_dir()
        and not path.is_symlink()
        and path.stat().st_uid == os.getuid()
        and path.stat().st_mode & 0o077 == 0
    )
    for name in ("counts.csv", ".replay"):
        item = path / name
        if item.is_file() and not item.is_symlink():
            print(name)
        elif name == ".replay" and item.is_dir() and not item.is_symlink():
            for f in sorted(item.rglob("*")):
                if not f.is_dir() or f.is_symlink():
                    print(json.dumps(str(f.relative_to(path))))


def numeric(v):
    if isinstance(v, dict):
        return all(numeric(x) for x in v.values())
    if isinstance(v, list):
        return all(map(numeric, v))
    return v is None or isinstance(v, (int, float))


def replay(source, exe, work):
    import numpy as np

    import air
    import air_report
    import capture
    import diagnosis
    import faults
    import personal
    import private_reference
    import score

    crop = source.crop
    result = {
        "frames": len(source.t),
        "tracking": int(sum(source.ar[2])),
        "reference": int(sum(source.ref[2])),
        "refined": int(source.ref is not source.ar),
        "upright_deg": 90 * crop.turn,
        "before_deg": crop.before.round(2).tolist(),
        "after_deg": crop.after.round(2).tolist(),
        "lost_deg": (crop.before - crop.after).round(2).tolist(),
        "drone_deg": capture.fov(np.array([0.55, 0.98, 0.5, 0.5]), 1, 1)
        .round(2)
        .tolist(),
        "passed": 1,
    }
    if source.ref is not source.ar:
        # Report disagreement without compensating the tracker for that drift.
        p, q, ok = source.ar
        r, s, valid = source.ref
        keep = ok & valid
        result["reference_common"] = int(keep.sum())
        result["reference_difference_cm"] = personal.quant(
            np.linalg.norm(p[keep] - r[keep], axis=1)
        )
        result["reference_difference_deg"] = personal.quant(
            np.degrees((q[keep].inv() * s[keep]).magnitude()), 1
        )
    with (work / "counts.csv").open("x") as file:
        rows = csv.writer(file)
        causes = ["lock", "a", "b", "c", "d", "e", "unknown"]
        rows.writerow(
            [
                "blocks",
                "pictures_only",
                "helpers",
                *causes,
                "covered_pct",
                "observed_pct",
                "corners",
                "matches",
                "support",
                "turn_deg",
                "error_cm",
                "limit_cm",
                "offline_correct",
                "inliers",
                "match_area_pct",
                "inlier_area_pct",
                *diagnosis.ORIGINS,
                *CHECKS,
            ]
        )
        for whole in (False, True):
            global phase
            phase = "split"
            rec = personal.Run(source, whole)
            ref, thin, res = personal.geometry(rec)
            audit_cells = faults.CellAudit(rec, ref[0])
            overlap = diagnosis.coverage(rec)
            budget(work)
            phase = "reference"
            correct, offline = private_reference.compare(rec)
            group = result["blocks" if whole else "prefix"] = {
                "offline": offline,
                "consistency_cm": personal.quant(res),
                "consistency_count": len(res),
                "scan": len(rec.keys[False]),
                "paired": len(rec.keys[True]),
                "depth_witnesses": len(rec.witnesses),
                "covered_pct": round(float(overlap[:, 0].mean() * 100), 2),
                "observed_pct": round(float(overlap[:, 1].mean() * 100), 2),
            }
            for mono in (False, True):
                for helpers in (True, False):
                    phase = "tracker"
                    flags = (True, mono, "helpers" if helpers else True)
                    audit = (
                        {"targets": audit_cells.targets, "all_votes": True}
                        if helpers
                        else {}
                    )
                    out = score.run(exe, rec, *flags, audit=audit)
                    phase = "score"
                    data, losses = personal.measure(
                        rec, flags, out, audit, ref, thin, overlap, correct
                    )
                    phase = "diagnosis"
                    evidence = audit_cells.measure(mono, out, audit)
                    # Avoid duplicating scan statistics on the speed-only pass.
                    scan = evidence.pop("scan")
                    if helpers:
                        references = {"original": audit_cells.base}
                        if rec.refined:
                            references["refined"] = audit_cells.ref
                        initial = set(map(tuple, out[2][out[2][:, 3] > 0, :3]))
                        scan["policies"] = air.evaluate(
                            rec, mono, initial, audit, references
                        )
                        for label in references:
                            for rule in scan["policies"].values():
                                counts = rule[label]
                                counts["cell_upper95_pct"] = air_report.upper(
                                    counts["wrong"], rule["free"]
                                )
                            require(
                                scan["policies"]["current"][label]["wrong"]
                                == scan[label]["count"]
                            )
                        require(
                            scan["policies"]["simple"]["lost"] == scan["buffer_cost"]
                        )
                        group["pictures_scan" if mono else "depth_scan"] = scan
                    active = scan["refined" if rec.refined else "original"]
                    require(
                        active["count"] == data["spin_wrong"]
                        and active["count"] + evidence["flight_only_reference_wrong"]
                        == data["wrong"]
                    )
                    data["offline_subset"] = diagnosis.opportunities(
                        rec, losses, correct
                    )
                    data["position_sources"] = {
                        label: sum(r["lock"] and r["origin"] == label for r in losses)
                        for label in diagnosis.ORIGINS
                    }
                    data["diagnosis"] = evidence
                    group[
                        ("pictures_" if mono else "depth_")
                        + ("helpers" if helpers else "speed")
                    ] = data
                    result["passed"] &= data["passed"]
                    for row, ok in zip(losses, correct, strict=True):
                        require(row["cause"] in causes and row["check"] in CHECKS)
                        tail = [row["turn"], 100 * row["error"], 100 * row["limit"]]
                        rows.writerow(
                            [
                                int(whole),
                                int(mono),
                                int(helpers),
                                *(int(row["cause"] == c) for c in causes),
                                round(row["covered"] * 100, 2),
                                round(row["observed"] * 100, 2),
                                row["corners"],
                                row["pairs"],
                                row["support"],
                                *(round(x, 3) if np.isfinite(x) else "" for x in tail),
                                int(ok),
                                row["inliers"],
                                round(row["match_area_pct"], 3),
                                round(row["inlier_area_pct"], 3),
                                *(
                                    int(row["lock"] and row["origin"] == label)
                                    for label in diagnosis.ORIGINS
                                ),
                                *(int(row["check"] == c) for c in CHECKS),
                            ]
                        )
                    del out, audit
                    budget(work)
            del rec, audit_cells
    os.link(work / "counts.csv", work.parent / "counts.csv")
    return result


phase = "input"


def run(kind, source, poses, dest, tracker):
    global phase
    import cv2

    import compose
    import personal
    import private_reference

    cv2.setNumThreads(1)
    work = workspace(dest)
    # The replay has two simultaneous anonymous streams, stdout and
    # diagnostics. A truncated stream fails the score parser.
    resource.setrlimit(resource.RLIMIT_FSIZE, (380_000_000, 380_000_000))
    try:
        budget(work)
        # No media is open or resident during compilation.
        phase = "build"
        compose.CACHE = work / "build"
        exe = compose.build(tracker_commit(tracker), compose.resolve("b0046a143"))
        budget(work)
        if kind == "own":
            phase = "input"
            data = personal.Input(source, poses)
            return replay(data, exe, work)
        phase = "film"
        return private_reference.film_result(source, exe)
    finally:
        shutil.rmtree(work)


def main():
    if sys.argv[1] == "--queued":
        sink = os.dup(1)
        with open(os.devnull, "wb") as null:
            os.dup2(null.fileno(), 1)
            os.dup2(null.fileno(), 2)
        try:
            kind, tracker, source, poses, dest = json.load(sys.stdin)
            result = run(
                kind, Path(source), Path(poses) if poses else None, Path(dest), tracker
            )
            require(numeric(result))
            output = json.dumps(result, allow_nan=False)
            code = 1 - result["passed"]
        except Exception:  # noqa: BLE001 - never echo input or library messages
            output = json.dumps({phase + "_failed": 1})
            code = 2
        os.write(sink, (output + "\n").encode())
        return code
    kind = sys.argv[1]
    require(kind in ("own", "film"))
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("--private", required=True, type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--poses", type=Path)
    parser.add_argument(
        "--tracker", default=DEFAULT_TRACKER if kind == "own" else "e24edbfc2"
    )
    opts = parser.parse_args(sys.argv[2:])
    if opts.list:
        require(opts.source is None and opts.poses is None)
        inventory(opts.private)
        return 0
    require(opts.source and (kind == "own" or not opts.poses))
    dest = opts.private
    require(not dest.is_symlink())
    dest = dest.resolve()
    args = [kind, tracker_commit(opts.tracker)]
    for path in (opts.source, opts.poses):
        if path:
            require(not path.is_symlink())
            path = path.resolve(strict=True)
            require(not path.is_relative_to(dest) and not dest.is_relative_to(path))
        args.append(str(path) if path else None)
    args.append(str(dest))
    # Keep user paths out of the scheduler and systemd command line.
    job = subprocess.run(
        [
            QUEUE,
            "timeout",
            "1170" if kind == "own" else "1750",
            sys.executable,
            "-IB",
            __file__,
            "--queued",
        ],
        cwd=HERE,
        input=json.dumps(args).encode(),
        stdout=subprocess.PIPE,
        check=False,
    )
    try:
        result = json.loads(job.stdout)
        require(numeric(result) and job.returncode in (0, 1, 2))
    except Exception:  # noqa: BLE001 - never echo input or library messages
        print('{"queue_failed":1}')
        return 2
    print(json.dumps(result, allow_nan=False))
    return job.returncode


if __name__ == "__main__":
    try:
        code = main()
    except (Exception, SystemExit):  # noqa: BLE001 - privacy boundary
        print('{"input_failed":1}')
        code = 2
    sys.exit(code)
