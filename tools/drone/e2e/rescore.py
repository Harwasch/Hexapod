"""Replay static simulated home batteries without starting the pilot or decoding video."""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

import position_notice
import compare
import exits
import wall_mode

VERSION = "reachable-v1"
HERE = compare.HERE
THIN = "ac443f9dc9d184ee2c3ee63bb8b1f20d01296896"


def build(work):
    root = work / "Sources"
    target = root / "Replay"
    target.mkdir(parents=True)
    for name in ("Package.swift", "Replay.swift"):
        shutil.copy(
            HERE / "benchmark/rescore" / name,
            work if name == "Package.swift" else target,
        )
    for name in (
        "Surface",
        "Footprint",
        "Reachability",
        "LegalViews",
        "ReachMask",
        "ReachScore",
        "PairBlur",
    ):
        shutil.copy(HERE / "Sources/Sortie" / (name + ".swift"), target)
    compare.sources(root, "DroneKit", compare.revision("1d917cd54"))
    compare.sources(root, "DroneSimulated", wall_mode.SIMULATOR)
    compare.aircraft(root)
    subprocess.run(
        [
            "swift",
            "build",
            "--package-path",
            work,
            "--disable-sandbox",
            "--jobs",
            "2",
            "-c",
            "release",
            "-Xswiftc",
            "-enable-testing",
        ],
        check=True,
    )
    return work / ".build/release/Replay"


def load(folder, name):
    return json.loads((folder / (name + ".json")).read_text())


def pose(position, yaw, pitch):
    t, u = math.sin(-yaw / 2), math.cos(-yaw / 2)
    s, c = math.sin(pitch / 2), math.cos(pitch / 2)
    return {"position": position, "rotation": [s * u, c * t, -s * t, c * u]}


def checked_pose(frame):
    if (
        len(frame["position"]) != 3
        or not all(math.isfinite(x) and abs(x) < 10000 for x in frame["position"])
        or len(frame["rotation"]) != 4
        or not math.isclose(math.hypot(*frame["rotation"]), 1.0, abs_tol=1e-7)
    ):
        raise ValueError("Invalid camera pose")
    return frame


def cameras(folder, outcome, motion=None):
    if motion is None and (folder / "score-poses.json").is_file():
        frames = load(folder, "score-poses")
        if isinstance(frames, dict):
            if frames["ceiling"] != outcome.get("ceiling"):
                raise ValueError("Saved pose treatment mismatch")
            frames = frames["value"]
        if len(frames) != outcome["reachable"]["cameras"]:
            raise ValueError("Incomplete scored exposures")
        return [checked_pose(frame) for frame in frames]
    # 20 Hz ticks include 4 Hz scorer exposures between video packets.
    # cameraPitch is optical. 'pitch' is the delayed noisy FC reading.
    shots = []
    frames = []
    yaw = lag = speed = turn = 0.0
    checked = 0
    reconstructed = False
    last = previous = None
    end = 20 * outcome["requestedSeconds"]
    with (folder / "ticks.jsonl").open() as log:
        for i, line in enumerate(log):
            t = json.loads(line)
            if (
                t["i"] != i
                or abs(t["time"] - (0.25 + 0.05 * i)) > 1e-7
                or t.get("ceiling") != outcome.get("ceiling")
            ):
                raise ValueError(f"Mixed or incomplete ticks at {i}")
            if i == 0 and t["truth"] != outcome.get("reachable", {}).get(
                "launch", [0, 0.06, 0]
            ):
                raise ValueError("Nonstandard launch")
            if (
                not math.isfinite(t["time"])
                or not -1.48 - 1e-7 <= t["cameraPitch"] <= 1.05 + 1e-7
            ):
                raise ValueError(f"Invalid exposure clock or pitch at {i}")
            reconstructed |= "trueYaw" not in t
            last = t["time"]
            angle = t.get("trueYaw", yaw)
            frame = pose(t["truth"], angle, t["cameraPitch"])
            frames.append(checked_pose(frame))
            if "exposureRotation" in t:
                j = t["n"] * 2
                if not 0 <= j <= i:
                    raise ValueError(f"Unknown exposure at tick {i}")
                x = frames[j]["rotation"]
                q = t["exposureRotation"]
                if min(math.dist(q, x), math.dist(q, [-v for v in x])) > 1e-7:
                    raise ValueError(f"Optical rotation mismatch at tick {i}")
                checked += 1
            if t["flight"] == "flying":
                if i % 5 == 0:
                    shots.append(frame)
                    if motion is not None:
                        if previous is None or "rate" not in t:
                            raise ValueError(f"Missing motion at tick {i}")
                        dy = math.remainder(angle - previous[0], math.tau)
                        dp = t["cameraPitch"] - previous[1]
                        motion.append(
                            {
                                "velocity": t["rate"],
                                "angular": math.hypot(dy, dp) / (last - previous[2]),
                            }
                        )
                if t["action"] == "none":
                    # At cutoff the harness drains the remaining packets
                    # without applying new sticks. Inputs expire after 250 ms.
                    if i < end:
                        turn = t["sticks"]["turn"]
                    for j in range(5):
                        applied = turn if (i - end) * 5 + j < 20 else 0
                        lag += (applied - lag) * (0.01 / 0.075)
                        speed += (lag - speed) * (0.01 / 0.12)
                        yaw += 0.01 * speed
            previous = (angle, t["cameraPitch"], last)
    if last is None or abs(last - outcome["time"]) > 1e-7:
        raise ValueError("Incomplete control clock")
    if shots and not checked and reconstructed:
        raise ValueError(
            "Cannot verify reconstructed heading without exposure rotations"
        )
    return shots


def scored_motion(folder, outcome, frames):
    if (folder / "score-motion.json").is_file():
        motion = load(folder, "score-motion")
        if isinstance(motion, dict):
            if motion["ceiling"] != outcome.get("ceiling"):
                raise ValueError("Saved motion treatment mismatch")
            motion = motion["value"]
    else:
        motion = []
        tick_frames = cameras(folder, outcome, motion)
        if len(tick_frames) != len(frames):
            raise ValueError("Motion clock differs from score poses")
        for a, b in zip(tick_frames, frames, strict=True):
            q, r = a["rotation"], b["rotation"]
            if (
                a["position"] != b["position"]
                or min(math.dist(q, r), math.dist(q, [-x for x in r])) > 1e-7
            ):
                raise ValueError("Motion and scored camera differ")
    if len(motion) != len(frames) or any(
        len(m["velocity"]) != 3
        or not math.isfinite(math.hypot(*m["velocity"], m["angular"]))
        or m["angular"] < 0
        for m in motion
    ):
        raise ValueError("Missing or invalid exposure motion")
    return motion


@cache
def check_pre_room_revision(revision):
    """Older batteries saved the divider in site.json before RoomCoverage existed."""
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Expected full harness revision")
    result = subprocess.run(
        ["git", "show", revision + ":tools/drone/e2e/Sources/Sortie/Loss.swift"],
        check=False,
        text=True,
        capture_output=True,
    )
    required = (
        "let area = Area(site.lot)",
        "scan: [area], mayFly: [area]",
        "heightLimit: site.world.space.ceiling",
        "direction != nil && snapshot.state.flight == .flying && i % 5 == 0",
        "surface?.observe(snapshot.state.truth)",
    )
    if (
        result.returncode
        or "RoomCoverage" in result.stdout
        or not all(token in result.stdout for token in required)
    ):
        raise ValueError(f"Missing room record or unverifiable harness {revision}")


def planner(folder, room, refs):
    """Offline/flight.py confirms the room, records depth D and logs ROOM_SCORE."""
    if room is None or room["scope"] != "confirmed room":
        return False
    if "D" in refs:
        return True
    log = folder / "worker.log"
    if log.is_file():
        with log.open(errors="replace") as lines:
            return any(line.startswith("ROOM_SCORE ") for line in lines)
    return False


def payload(folder, legacy_room=False):
    exits.check(folder)
    outcome = load(folder, "outcome")
    refs = load(folder.parent, "refs")
    seed = outcome["seed"]
    if not re.fullmatch(f"homes?-{seed}", folder.name) or any(
        (folder / (k + ".json")).exists() for k in ("scene", "owner", "people-script")
    ):
        raise ValueError("Requires a static home battery")
    if refs["S"] not in (wall_mode.SIMULATOR, THIN):
        raise ValueError(f"Unverified simulator {refs['S']}")
    site = load(folder, "site")
    if site.get("ceiling") != outcome.get("ceiling"):
        raise ValueError("Mixed site and outcome")
    layout = site["layout"]
    if "doors" in refs or outcome["delivery"] != "phone" or layout not in range(8):
        raise ValueError("Unsupported site, delivery or changing permission")
    plan = site.get("plan")
    if folder.name.startswith("homes-") and (
        not 1 <= seed <= 40 or plan != (seed if seed > 8 else None)
    ):
        raise ValueError("Missing or mixed floor plan")
    if plan is not None and (
        folder.name != f"homes-{seed}"
        or refs["S"] != wall_mode.SIMULATOR
        or layout != 1
    ):
        raise ValueError("Unsupported plan geometry")
    room = outcome.get("room")
    if room is None and not legacy_room:
        check_pre_room_revision(refs["F"])
    elif room and room["scope"] not in (
        "start room in confirmed home",
        "confirmed room",
    ):
        raise ValueError("Unsupported layout or permission")
    if legacy_room and room and room["scope"] != "confirmed room":
        raise ValueError("--legacy-room contradicts the recorded permission")
    thin = load(folder, "thin") if (folder / "thin.json").exists() else None
    if isinstance(thin, dict):
        thin = thin["value"]
    extra = []
    if refs["S"] == THIN:
        if thin not in ("dark", "wall"):
            raise ValueError("Missing thin treatment")
        if thin == "wall" and layout != 7:
            import thin as audit

            extra.append(audit.objects(layout, seed, thin)["pole"])
    elif thin not in (None, "dark"):
        raise ValueError("Unexpected thin treatment")
    clipped = legacy_room or planner(folder, room, refs)
    data = {
        "seed": seed,
        "layout": layout,
        "plan": plan,
        "launch": outcome["reachable"]["launch"]
        if "reachable" in outcome
        else [0, 0.06, 0],
        "room": room["outline"] if room else None,
        "legacyRoom": clipped,
        "roomOnly": clipped or bool(
            room and room["scope"] == "confirmed room" and site.get("thresholdZ") is not None
        ),
        "doorX": site.get("doorX"),
        "thresholdZ": site.get("thresholdZ"),
        "ceiling": outcome.get("ceiling"),
        "cameras": cameras(folder, outcome),
        "extra": extra,
    }
    if "tourRoute" in outcome:
        import thin as audit

        # The first fixture excluded a narrower launch column. Replay its
        # actual boxes only on those exact revisions. New audits use 1.4 m.
        original = refs["F"] in {
            "cdd8a4052ce03126c4f39893601de5c4082d7b6b",
            "4f9696f8845e56ad1fb02503169320adb4e698e9",
        }
        route = audit.fixture(folder, outcome, launch_half=0.5 if original else 1.4)
        data["extra"].extend([o["low"], o["high"]] for o in route["objects"])
        data["stops"] = [checked_pose(p) for p in route["stops"]]
    elif (folder / "route.json").exists() or (folder / "tour-route.json").exists():
        raise ValueError("Missing tour route treatment in outcome")
    if (folder / "tour.json").exists():
        history = load(folder, "tour")
        if (
            history["seed"] != seed
            or history["layout"] != layout
            or history["ceiling"] != data["ceiling"]
        ):
            raise ValueError("Tour metadata mismatch")
        if len(history["stops"]) != outcome["tourViews"]:
            raise ValueError("Incomplete planned stops")
        data["stops"] = [checked_pose(p) for p in history["stops"]]
    return outcome, data


def verify(outcome, result, legacy_room=False, verified_footprint=False):
    if result["version"] != VERSION or outcome.get("ceiling") != result.get("ceiling"):
        raise ValueError("Mixed score versions or arms")
    for scope, original in [("home", outcome), ("room", outcome.get("room"))]:
        if original is None:
            continue
        for metric in ("coarse", "close", "surface"):
            if metric == "surface" and scope == "room":
                continue
            target = "room" if legacy_room and metric == "surface" else scope
            if target == "home" and verified_footprint:
                continue
            if not math.isclose(
                result[target][metric]["legacy"],
                original[metric],
                abs_tol=1e-10,
                rel_tol=0,
            ):
                raise ValueError(f"Legacy {target} {metric} mismatch")


def replay(folder, binary, cache_dir=None, use_cache=True, legacy_room=False):
    outcome, data = payload(folder, legacy_room)
    if data["roomOnly"]:
        metrics = ("coarse", "close") if data["legacyRoom"] else ("coarse", "close", "surface")
        data["legacyCheck"] = {key: outcome[key] for key in metrics}
    if use_cache:
        data["folder"] = str(folder.resolve())
        if cache_dir is not None:
            data["cache"] = str(cache_dir.resolve())
    missing = None
    try:
        data["motion"] = scored_motion(folder, outcome, data["cameras"])
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        missing = str(exc)
    run = subprocess.run(
        [binary],
        input=json.dumps(data, allow_nan=False),
        text=True,
        capture_output=True,
        check=False,
        env=dict(os.environ, SWIFT_DETERMINISTIC_HASHING="1"),
    )
    if run.returncode:
        raise ValueError(run.stderr.strip())
    results = json.loads(run.stdout)
    results["pilotExit"] = exits.code(folder)
    flight = results["flight"]
    verified = results.pop("verifiedLegacy", None)
    if data["roomOnly"]:
        if verified is not True or any("home" in results.get(k, {}) for k in ("flight", "projection", "blur")):
            raise ValueError("Legacy footprint mismatch or invalid start-room scope")
    verify(outcome, flight, data["legacyRoom"], verified_footprint=data["roomOnly"])
    if data["legacyRoom"]:
        results["legacySurfaceScope"] = (
            "room (--legacy-room)" if legacy_room else "room (planner record)"
        )
    if missing is not None:
        results["blurUnavailable"] = missing
    elif "blur" in outcome:
        expected = {"room": outcome["blur"]["room"]} if data["roomOnly"] else outcome["blur"]
        if results.get("blur") != expected:
            raise ValueError("Blur pair counts differ from the recorded flight")
    results["positionWarning"] = position_notice.WARNING
    (folder / (VERSION + ".json")).write_text(
        json.dumps(results, indent=2, allow_nan=False) + "\n"
    )
    return results


def blur_table(rows):
    if not rows:
        return []
    lines = [
        "## Simulated 4K pairs under one pixel of estimated blur",
        "",
        "Both pictures must qualify. Dim (1/30 s) / room (1/120 s) / daylight (1/800 s). A dash means zero scored pairs.",
        "",
        "| Flight | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, blur in rows:
        cells = []
        for metric in ("surface", "coarse", "close"):
            for scope in ("room", "home"):
                if scope == "home" and scope not in blur:
                    cells.append("room only")
                    continue
                count = blur[scope][metric]
                cells.append(
                    " / ".join(
                        f"{count[k] / count['pairs']:.2%}"
                        for k in ("dim", "room", "daylight")
                    )
                    if count["pairs"]
                    else "—"
                )
        lines.append("| " + " | ".join([name, *cells]) + " |")
    return lines + [""]


def table(rows):
    lines = [
        "## Simulated " + VERSION,
        "",
        "Each triple gives legacy / reachable-v1 / proven unreachable. Room 3D legacy is a replay of the original patch mask. See JSON for unresolved weights.",
        "",
        "| Flight | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |",
        "|---|---|---|---|---|---|---|",
    ]

    def triple(v):
        result = " / ".join(
            "—" if v.get(k) is None else f"{v[k]:.2%}"
            for k in ("legacy", "score", "unreachable")
        )

        if v.get("unresolvedShare"):
            result += f" (+{v['unresolvedShare']:.4%} unresolved)"
        return result

    for name, v in rows:
        values = [
            "room only" if s == "home" and s not in v else triple(v[s][m])
            for m in ("surface", "coarse", "close")
            for s in ("room", "home")
        ]
        lines.append(
            "| " + " | ".join([name + " " + v.get("ceiling", ""), *values]) + " |"
        )
    return lines + [""]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument(
        "--expect", type=int, help="Required number of batteries across roots"
    )
    parser.add_argument(
        "--legacy-room", action="store_true",
        help="Input came from the room planner but lacks the harness markers",
    )
    parser.add_argument(
        "--plan-timeout", type=int, default=600, help="Seconds per mask including lock wait"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--cache", type=Path, help="Directory shared by all replay jobs")
    group.add_argument("--no-cache", action="store_true", help="Recompute without reading or writing masks")
    args = parser.parse_args()
    if not 1 <= args.plan_timeout <= 86400:
        parser.error("Expected --plan-timeout between 1 and 86400")
    os.environ["SORTIE_MASK_SECONDS"] = str(args.plan_timeout)
    roots = [p.resolve() for p in args.roots]
    shared = args.cache.resolve() if args.cache else roots[0] / ("." + VERSION)
    os.chdir(HERE.parents[2])
    failed = False
    folders = sorted(
        {
            p
            for root in roots
            for p in [root, *root.rglob("home*-*")]
            if p.is_dir() and re.fullmatch("homes?-[0-9]+", p.name)
        }
    )
    if not folders or args.expect and args.expect != len(folders):
        parser.error(
            f"Found {len(folders)} home batteries, expected {args.expect or 'at least one'}"
        )
    with tempfile.TemporaryDirectory() as tmp:
        binary = build(Path(tmp))
        with ThreadPoolExecutor(args.jobs) as pool:
            jobs = {
                p: pool.submit(replay, p, binary, shared, not args.no_cache, args.legacy_room)
                for p in folders
            }
            for root in roots:
                rows = []
                blur_rows = []
                errors = []
                for folder, job in jobs.items():
                    if not folder.is_relative_to(root):
                        continue
                    name = (
                        str(folder.relative_to(root)) if root != folder else folder.name
                    )
                    try:
                        result = job.result()
                        if "legacySurfaceScope" in result:
                            name += " legacy surface " + result["legacySurfaceScope"]
                        if result["pilotExit"] is None:
                            name += " (exit unrecorded)"
                        rows.append((name, result["flight"]))
                        if "blur" in result:
                            blur_rows.append(
                                (
                                    name + " " + result["flight"].get("ceiling", ""),
                                    result["blur"],
                                )
                            )
                        if "blurUnavailable" in result:
                            errors.append(
                                f"Blur unavailable {name} — {result['blurUnavailable']}"
                            )
                        if "projection" in result:
                            rows.append(
                                (name + " (planned only)", result["projection"])
                            )
                    except (
                        KeyError,
                        ValueError,
                        TypeError,
                        OSError,
                        IndexError,
                    ) as exc:
                        errors.append(f"Unscored {name} — {exc}")
                if not rows:
                    errors.append(f"No scorable homes under {root}")
                failed |= bool(errors)
                report = position_notice.markdown("\n".join(table(rows) + blur_table(blur_rows) + errors)) + "\n"
                if root.is_dir():
                    (root / (VERSION + ".md")).write_text(report)
                print(report)
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
