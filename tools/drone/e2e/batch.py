"""Full simulated batteries with the real tracker, in parallel, outside the shared machine.

Any mix of guard (A), tracker (C), explorer (G) and simulator (S) commits flies the same
harness. One core and about 150 MB per flight. Existing flights are kept, so an interrupted
batch resumes with the same command.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice
import planning
import activity
import async_frames
import ceilings
import doors
import draught as air
import ends
import exits
import losses
import people as encounters
import precision
import wall_mode
import assumptions

HERE = Path(__file__).resolve().parent
os.chdir(HERE.parents[2])
MOVED = 20
PEOPLE_SIMULATOR = "4fa974f8548273bc11553f87f91496f9aed67188"
SCENARIOS = (
    "empty",
    "sitting",
    "standing",
    "past",
    "rise",
    "door",
    "behind",
    "side",
    "below",
    "child",
    "run",
    "sit-down",
    "two",
    "dog",
)
THIN_SIMULATOR = "ac443f9dc9d184ee2c3ee63bb8b1f20d01296896"


def treatment(folder, name, default):
    path = folder / (name + ".json")
    return json.loads(path.read_text()) if path.exists() else default


def in_docker(image, bin_dir, mounts):
    """Put the Swift tools of an image on PATH. The result runs on the host."""
    bin_dir.mkdir()
    volumes = " ".join(f"-v '{m}:{m}'" for m in mounts)
    for tool, extra in (
        ("swift", "--static-swift-stdlib"),
        ("clang++", ""),
        ("nm", ""),
        ("objdump", ""),
    ):
        path = bin_dir / tool
        path.write_text(
            f"#!/bin/sh\nexec docker run --rm -u {os.getuid()}:{os.getgid()} -e HOME=/tmp {volumes} "
            f"-w '{os.getcwd()}' {image} {tool} \"$@\" {extra}\n"
        )
        path.chmod(0o755)
    os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"


def compile_pilot(out, refs, image, walls="same"):
    from compare import build, check_walls, prepare, revision, simulator_ref, sources

    refs = {key: revision(value) for key, value in refs.items() if value is not None}
    refs["F"] = revision("HEAD")
    refs["S"] = simulator_ref(refs["A"], refs["S"])
    check_walls(refs["S"], walls)
    out.mkdir(parents=True, exist_ok=True)
    wall_mode.record(out, walls)
    old = out / "refs.json"
    if (out / "pilot").exists():
        if json.loads(old.read_text()) != refs:
            sys.exit(f"{out} holds other commits. Use a new directory.")
        if not (out / "frames.txt").exists():
            # Built before the gate. Never add flights of a faulty pilot.
            check_frames(out, out / "pilot")
        return
    with tempfile.TemporaryDirectory(prefix="batch-") as temp:
        if image:
            in_docker(image, Path(temp) / "bin", [os.getcwd(), temp, out])
        work = Path(temp) / "work"
        work.mkdir()
        prepare(work)
        sources(work / "Sources", "DroneSimulated", refs["S"])
        binary = build(
            work,
            refs["C"],
            refs["G"],
            out,
            refs["A"],
            ground=refs.get("ground"),
            owner="doors" in refs,
        )
        check_frames(out, binary)
        old.write_text(json.dumps(refs, indent=2))
        shutil.copy2(binary, out / "pilot")


def check_frames(out, binary):
    """Swift 6.2 can write past an async frame. Refuse that pilot before it flies."""
    try:
        text = async_frames.check(binary)
    except (ValueError, OSError) as error:
        sys.exit(f"FAIL memory gate · {error}")
    print(text, flush=True)
    (out / "frames.txt").write_text(text + "\n")


def landing_policy(value):
    if value in ("none", "no") or (
        re.fullmatch(r"yes:[0-9]+(?:\.[0-9]+)?", value)
        and math.isfinite(float(value[4:]))
    ):
        return value
    raise ValueError("Expected yes:SECONDS, no or none")


def landing_options(parser):
    parser.add_argument(
        "--guard",
        dest="A",
        help="Guard ref. Defaults to 1d917cd54 with a ground check, otherwise HEAD.",
    )
    parser.add_argument(
        "--ground",
        help="Registered matcher ref (default 829b2b1cb), or none for no overlay.",
    )
    parser.add_argument(
        "--land-person",
        type=landing_policy,
        metavar="yes:SECONDS|no|none",
        help="Simulated answer to Clear to land? Default yes:4. Use none for silence.",
    )


def select_landing(parser, args, *, guarded):
    if guarded:
        args.land_person = args.land_person or "yes:4"
        args.ground = None if args.ground == "none" else args.ground or "829b2b1cb"
    elif args.land_person or args.ground:
        parser.error("--land-person and --ground need a guarded flight")
    # The guard in this checkout predates PadPicture. Never replace a
    # supplied guard or silently drop the required registered picture.
    args.A = args.A or ("1d917cd54" if args.ground else "HEAD")


def people_script(value, key, walls):
    if value is None:
        return None
    kind, sep, number = value.partition(":")
    site, seed = key.split(":")
    if site != "home" or (kind == "door" and walls != "own"):
        raise ValueError("Use --people with home flights and --walls own for door")
    number = number if sep else seed
    if (
        kind not in SCENARIOS
        or not re.fullmatch("[0-9]{1,20}", number)
        or int(number) >= 2**64
    ):
        raise ValueError("Expected a people scenario with optional unsigned seed")
    return f"{kind}:{int(number)}"


def fly(
    out,
    key,
    seconds,
    readings="realistic",
    *,
    story=None,
    layout=1,
    owner=None,
    land_person=None,
    thin="dark",
    people=None,
    scan_person=None,
    ceiling=None,
    tour_prefix=None,
    tour_route=None,
    draught=None,
    draught_start=None,
    draught_direction=None,
    inputs=None,
    timeout_seconds=None,
    planner=None,
    door_wind=None,
    proof=None,
):
    site, seed = key.split(":")
    if not re.fullmatch(r"[a-z][a-z-]*", site) or not seed.isdecimal():
        raise ValueError("Invalid flight name")
    survey = site in ("survey", "survey-camera", "survey-gps", "straight")
    if scan_person is not None and (
        scan_person not in ("follow", "ignore", "move") or survey or story
    ):
        raise ValueError("Scan person needs a guarded battery")
    if thin not in ("dark", "wall") or (
        thin == "wall" and site not in ("home", "homes", "doorway", "lowlight", "glass")
    ):
        raise ValueError("Thin wall treatment needs a room")
    config = assumptions.settings(inputs)
    if inputs and treatment(out, "refs", {}).get("S") != wall_mode.SIMULATOR:
        raise ValueError("Truth overrides require the pinned wall simulator")
    folder = out / f"{site}-{seed}"
    if proof is not None and (ceiling not in ("pose", "map,pose") or type(proof) is not int
                              or proof not in (0, 4, 8, 16) or planner or survey):
        raise ValueError("UPPER LIMIT requires ideal position and proof interval 0/4/8/16")
    if folder.exists() and treatment(folder, "door-wind", None) != door_wind:
        raise ValueError("Use a separate door wind folder")
    if door_wind and any((survey, ceiling, planner, story, draught, tour_route, owner, inputs)):
        raise ValueError("Door wind has its own family")
    if folder.exists() and treatment(folder, "planner-input", None) != planner:
        raise ValueError("Use a fresh directory for a different timing treatment")
    if planner and (survey or story or ceiling in ("all", "tour") or tour_route):
        raise ValueError("Timed planner needs a guarded explorer flight")
    if (folder / "outcome.json").exists():
        prior = treatment(folder, "outcome", {}).get("assumptions")
        if prior != {k: config[k] for k in ("sha256", "overrides")} and (prior or inputs):
            raise ValueError("Use a fresh directory for different assumptions")
    if folder.exists() and (story or (folder / "scene.json").exists()):
        raise ValueError("Use a fresh directory for a recorded flight")
    walls = wall_mode.read(out)
    script_people = people_script(people, key, walls)
    if script_people and story:
        raise ValueError("Use --people on guarded batches")
    residual = air.parse(draught, draught_start, draught_direction)
    if residual and survey:
        raise ValueError("Draught needs a guarded flight")
    slip = folder / "draught.json"
    person = folder / "land-person.json"
    if land_person is not None:
        landing_policy(land_person)
        if survey:
            raise ValueError("Landing needs a guarded flight")
    script = folder / "owner.json"
    if owner and (
        story or survey or site not in {"home", "homes", "doorway", "lowlight", "glass"}
    ):
        raise ValueError("The scripted owner needs a guarded room flight")
    if tour_route is not None and (
        tour_route not in ("clean", "dark", "wall")
        or site != "home"
        or thin != "dark"
        or readings != "realistic"
        or any(
            (
                ceiling,
                story,
                owner,
                people,
                residual,
                land_person != "none",
                scan_person != "follow",
            )
        )
    ):
        raise ValueError(
            "Guarded tour needs a fixed-pad home with ordinary sensors and no landing answer"
        )
    if folder.exists() and treatment(folder, "tour-route", None) != tour_route:
        raise ValueError("Use a fresh directory for a different tour route")
    if tour_prefix and ceiling != "tour":
        raise ValueError("Only simulated tours can continue")
    ceiling_record = None
    if ceiling:
        if (
            ceiling not in ceilings.ARMS
            or not (
                site in ("home", "homes")
                or (ceiling == "map,pose" and site in ("factory", "ranch"))
            )
            or any((story, owner, residual, people, land_person not in ("none", None)))
        ):
            raise ValueError(
                "Ceiling requires an unoccupied simulated home with no landing answer"
            )
        ceiling_record = {
            "ceiling": ceilings.label(ceiling),
            "seconds": seconds,
            "walls": walls,
            "readings": readings,
            "scan": scan_person,
            "thin": thin,
            "landing": land_person,
        }
        if proof is not None:
            ceiling_record["ceiling"] += f" · UPPER LIMIT · proofs {proof} s"
        if tour_prefix:
            ceiling_record["prior"] = hashlib.sha256(
                tour_prefix.read_bytes()
            ).hexdigest()
    if folder.exists() and treatment(folder, "ceiling", None) != ceiling_record:
        raise ValueError("Use a fresh directory for a different ceiling")
    if (folder / "outcome.json").exists():
        if ceiling:
            return folder
        if treatment(folder, "people-script", None) != script_people:
            raise ValueError("Use a fresh directory for different people")
        if treatment(folder, "scan-person", None) != scan_person:
            raise ValueError("Use a fresh directory for a different scan person")
        if treatment(folder, "thin", "dark") != thin:
            raise ValueError("Use a fresh directory for different thin objects")
        if (json.loads(slip.read_text()) if slip.exists() else None) != residual:
            raise ValueError("Use a fresh directory for a different draught")
        if (json.loads(person.read_text()) if person.exists() else None) != land_person:
            raise ValueError("Use a fresh directory for a different landing answer")
        if (json.loads(script.read_text()) if script.exists() else None) != owner:
            raise ValueError("Use a fresh directory for a different owner")
        wall_mode.record(folder, walls)
        old = json.loads((folder / "outcome.json").read_text())
        if old.get("readings", "perfect-readings") != readings:
            raise ValueError("Use a fresh directory for different readings")
        if old.get("seconds" if survey else "requestedSeconds") != seconds:
            raise ValueError("Use a fresh directory for a different duration")
        return folder
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    (folder / "thin.json").write_text(json.dumps(thin))
    wall_mode.record(folder, walls)
    env = dict(
        os.environ,
        SORTIE_INPUTS=json.dumps(config, allow_nan=False),
        SORTIE_WALLS=walls,
        SORTIE_THIN=thin,
        DRONE_READINGS=readings,
        SORTIE_DIRECTION="1",
        SORTIE_CUE=site.partition("-")[2] if site.startswith("survey-") else "none",
        SORTIE_SECONDS=str(seconds),
        SORTIE_SEED=seed,
        SORTIE_MODE="phone",
        SORTIE_METRE="0",
        SORTIE_WITHOUT="",
        SORTIE_MASK_CACHE=os.environ.get(
            "SORTIE_MASK_CACHE", str(out.resolve().parent / ".reachable-v1")
        ),
        SWIFT_DETERMINISTIC_HASHING="1",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    for field in (
        "DOOR_WIND", "PROOF",
        "PLANNER_FACTOR", "PLANNER_REPLAY", "PLANNER_PLANT",
        "CEILING",
        "TOUR_PREFIX",
        "TOUR_ROUTE",
        "REPLAY",
        "STORY",
        "ARCHIVE",
        "LAYOUT",
        "OWNER",
        "LAND_PERSON",
        "SCAN_PERSON",
        "PEOPLE",
        "DRAUGHT",
    ):
        env.pop("SORTIE_" + field, None)
    if proof is not None:
        env["SORTIE_PROOF"] = str(proof)
    if door_wind:
        env["SORTIE_DOOR_WIND"] = json.dumps(door_wind, allow_nan=False)
        (folder / "door-wind.json").write_text(env["SORTIE_DOOR_WIND"])
    if planner:
        (folder / "planner-input.json").write_text(json.dumps(planner))
        env["SORTIE_PLANNER_FACTOR"] = str(planner["factor"])
        if planner.get("plant"):
            env["SORTIE_PLANNER_PLANT"] = str(planner["plant"])
        if planner.get("replay"):
            data = Path(planner["replay"]).read_bytes()
            if hashlib.sha256(data).hexdigest() != planner["sha256"]:
                raise ValueError("Replay timing changed")
            copy = folder / "planner-fixed.json"
            copy.write_bytes(data)
            env["SORTIE_PLANNER_REPLAY"] = str(copy.resolve())
    if tour_route:
        env["SORTIE_TOUR_ROUTE"] = tour_route
        (folder / "tour-route.json").write_text(json.dumps(tour_route))
    if ceiling:
        env["SORTIE_CEILING"] = ceiling
        if tour_prefix:
            env["SORTIE_TOUR_PREFIX"] = str(tour_prefix)
        (folder / "ceiling.json").write_text(json.dumps(ceiling_record))
    if script_people:
        env["SORTIE_PEOPLE"] = script_people
        (folder / "people-script.json").write_text(json.dumps(script_people))
    if scan_person is not None:
        env["SORTIE_SCAN_PERSON"] = scan_person
        (folder / "scan-person.json").write_text(json.dumps(scan_person))
    if residual:
        env["SORTIE_DRAUGHT"] = json.dumps(residual, allow_nan=False)
        slip.write_text(env["SORTIE_DRAUGHT"])
    if land_person is not None:
        env["SORTIE_LAND_PERSON"] = land_person
        person.write_text(json.dumps(land_person))
    if owner:
        env["SORTIE_OWNER"] = ",".join(owner)
        script.write_text(json.dumps(owner))
    if story:
        env.update(
            SORTIE_STORY=str(story),
            SORTIE_LAYOUT=str(layout),
            SORTIE_ARCHIVE=str(folder / "camera.hevc"),
        )
    command = (
        ["survey", "straight" if site == "straight" else "ranch"]
        if survey
        else ["loss", site]
    )
    with (folder / "worker.log").open("wb") as log:
        if ceiling:
            log.write((ceiling_record["ceiling"] + "\n").encode())
            log.flush()
        argv = [out / "pilot", *command, folder, sys.executable, HERE / "codec.py"]
        if timeout_seconds is not None:
            # GNU timeout bounds the pilot and its codec child as one process group.
            if type(timeout_seconds) is not int or timeout_seconds <= 0:
                raise ValueError("Expected a positive pilot deadline")
            argv = ["timeout", "-k", "3", str(timeout_seconds), *argv]
        code = subprocess.run(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            check=False,
        ).returncode
    if code == 0 and (folder / "outcome.json").exists():
        record = {k: config[k] for k in ("sha256", "overrides")}
        path = folder / "outcome.json"
        outcome = json.loads(path.read_text())
        if "assumptions" in outcome:
            if outcome["assumptions"] != record:
                raise ValueError("Aircraft recorded different simulation inputs")
        elif inputs:
            raise ValueError("Pilot did not acknowledge truth overrides")
        else:
            # Legacy survey output has its own schema.
            outcome["assumptions"] = record
            path.write_text(json.dumps(outcome, sort_keys=True))
    if ceiling and code == 0:
        ceilings.seal(folder, ceiling, proof)
    exits.record(folder, code, ceilings.label(ceiling) + "\n" if ceiling else "")
    print(
        ceilings.label(ceiling) + " ended" if ceiling else "ended",
        folder.name,
        code,
        "walls",
        walls,
        flush=True,
    )
    return folder


def landing_row(folder, ending):
    """Show the answering prompt and link the complete history, including withdrawals."""
    script = folder / "land-person.json"
    if not script.exists():
        if ending.proof == "person":
            raise ValueError("Missing landing script")
        return None
    policy = landing_policy(json.loads(script.read_text()))
    events = losses.landing_events(folder)
    since = None
    asked = answered = down = pending = None
    count = 0
    last = -math.inf
    for event in events:
        kind, now = event["kind"], event["time"]
        x, y, z = event["place"]
        if (
            not last <= now <= ending.last
            or not all(map(math.isfinite, (x, y, z)))
            or down
        ):
            raise ValueError("Invalid landing event")
        last = now
        if kind == "touchdown":
            down = event
        elif (
            kind == "ask"
            and not pending
            and not (answered and answered["kind"] == "yes")
        ):
            count += 1
            pending = event
            since = now
            if not answered:
                asked = asked or event
        elif kind == "renew" and pending:
            if now <= since + 10:
                raise ValueError("Premature landing renewal")
            since = now
        elif kind == "expired" and pending:
            if (
                not since <= event["pressed"] <= since + 10
                or now <= event["pressed"] + 1
            ):
                raise ValueError("Invalid landing tap expiry")
        elif kind == "withdraw" and pending:
            pending = None
        elif kind in ("yes", "no") and pending and policy != "none":
            delay = 0.5 if policy == "no" else max(0.5, float(policy[4:]))
            should_tap = policy != "no" and event.get("clear") is True
            pressed = event["pressed"] if "id" in event else now
            if (
                pressed < pending["time"] + delay
                or not pressed <= now <= pressed + 1
                or ("id" in event and not since <= pressed <= since + 10)
                or (kind == "yes") != should_tap
                or math.dist((x, z), pending["place"][::2]) > 0.3
            ):
                raise ValueError("Invalid landing answer")
            asked, answered, pending = pending, event, None
        else:
            raise ValueError("Unexpected landing event")
    yes = answered and answered["kind"] == "yes"
    if bool(yes) != (ending.proof == "person") or (
        yes and ending.descent != answered["time"]
    ):
        raise ValueError("Answer does not match guard landing")
    if bool(down) != (ending.status == "landed"):
        raise ValueError("Touchdown does not match flight")

    def point(event):
        if not event:
            return "—"
        place = ", ".join(f"{v:.2f}" for v in event["place"])
        return f"{event['time']:.2f} s ({place})"

    response = f"{answered['kind']} {point(answered)}" if answered else "—"
    return f"| [{folder.name}]({folder.name}/landing.json) | {policy} | {count} | {point(asked)} | {response} | {point(down)} |"


def scan_row(folder, outcome, moves=None):
    policy = treatment(folder, "scan-person", None)
    if policy is None:
        return None
    record = json.loads((folder / "scan.json").read_text())
    events = record["events"]
    if not events or record["policy"] != policy:
        raise ValueError("Missing or mismatched phone scan")
    changed = [e for e in events if e.get("action") == "Move pad"]
    for event in changed:
        if (
            policy != "move"
            or event["prompt"] != "Move pad"
            or not event["frames"]
            or event["padFrom"] == event["padTo"]
        ):
            raise ValueError("Invalid pad move")
    last = events[-1]
    launched = outcome.get("launch")
    if (
        record["ready"] != (last["check"] == "Ready")
        or (launched is not None and not record["ready"])
        or not 0 <= last["finished"] <= 60
        or (policy == "ignore" and (len(events) != 1 or last["frames"]))
    ):
        raise ValueError("Invalid phone scan or launch")
    if changed:
        with (folder / "ticks.jsonl").open() as ticks:
            if json.loads(ticks.readline())["truth"] != changed[-1]["padTo"]:
                raise ValueError("Aircraft did not start on moved pad")
    if policy == "move" and moves is not None:
        moves.append(
            {
                "asked": any(e["prompt"] == "Move pad" for e in events),
                "moved": bool(changed),
                "ready": record["ready"],
                "launched": launched is not None,
                "after": bool(changed) and launched is not None,
            }
        )
    lift = "—" if launched is None else f"{launched:.2f}"
    return (
        f"| [{folder.name}]({folder.name}/scan.json) | {policy} | {events[0]['prompt']} "
        f"| {sum(e['frames'] for e in events)} | {last['finished']:.2f} | {last['prompt']} | {lift} |"
    )


def move_summary(moves):
    def count(key):
        return sum(m[key] for m in moves)

    return (
        f"Pad policy move · {len(moves)} records · asked {count('asked')} · "
        f"moved {count('moved')} · ready {count('ready')} · "
        f"took off {count('launched')}/{len(moves)} · took off after moving {count('after')}"
    )


def score(folder):
    if not (folder / "outcome.json").exists():
        return None
    outcome = json.loads((folder / "outcome.json").read_text())
    locked = beyond = pictures = flying = 0
    worst = travel = 0.0
    survey = 0
    mark = None
    rows, progress = [], []
    actions = activity.Activity()
    ending = ends.Ending()
    last_gain = -math.inf
    no_gain = 0
    previous = (0.0, 0.0, 0.0)
    with (folder / "ticks.jsonl").open() as lines:
        for line in lines:
            t = json.loads(line)
            ending.observe(t)
            actions.observe(t)
            flying += t["flight"] == "flying"
            survey += t["phase"] == "explore" and t["flight"] == "flying"
            # Count legs of half a metre: sway over the pad is not travel.
            if t["flight"] == "flying":
                coverage = tuple(t[k] for k in ("coarse", "close", "surface"))
                if not all(
                    0 <= a <= b <= 1 for a, b in zip(previous, coverage, strict=True)
                ):
                    raise ValueError("Invalid coverage series")
                if coverage != previous:
                    last_gain = flying
                    progress.append(
                        {
                            "secondsFlying": flying * 0.05,
                            "coarse": coverage[0],
                            "close": coverage[1],
                            "surface": coverage[2],
                            "tracker": "DroneTracker",
                        }
                    )
                no_gain += flying - last_gain >= 100
                previous = coverage
                here = t["truth"]
                step = math.dist(here, mark) if mark else 0
                if mark is None or step >= 0.5:
                    travel, mark = travel + step, here
            if t.get("n") is None:
                continue
            pictures += 1
            rows.append(
                {
                    "n": t["n"],
                    "cruise": t["pictureFlight"] == "flying",
                    "clearance": t["clearance"],
                    "moving": t["pictureSpeed"] > 0.1,
                    "lock": t.get("allowance") is not None,
                    "bound": t.get("allowance"),
                    "error": t.get("error"),
                    "camera": t["cameraLock"],
                }
            )
            if t.get("allowance") is not None and t.get("error") is not None:
                if not 0 < t["allowance"] < math.inf:
                    raise ValueError("Invalid position bound")
                locked += 1
                ratio = t["error"] / t["allowance"]
                worst = max(worst, ratio)
                beyond += ratio > 1
    with (folder / "coverage.jsonl").open("w") as stream:
        for event in progress:
            print(json.dumps(dict(event, positionWarning=position_notice.WARNING), allow_nan=False), file=stream)
    return {
        **outcome,
        **precision.precision(
            rows,
            home=not folder.name.startswith("ranch-"),
            contact=outcome.get("contact") is True,
        ),
        "no_gain": no_gain / flying if flying else 1,
        "activity": actions,
        "end": ending.finish(outcome),
        "views": actions.views * 1200 / flying
        if actions.views is not None and flying
        else None,
        "pictures": pictures,
        "locked": locked,
        "beyond": beyond,
        "worst": worst,
        "survey": survey * 0.05,
        "travel": travel,
        "idle": 1 - survey / max(1, flying),
    }


def report(out, keys, stall):
    kind = wall_mode.common(
        [out]
        + [
            out / key.replace(":", "-")
            for key in keys
            if (out / key.replace(":", "-")).exists()
        ]
    )
    if all(
        key.partition(":")[0] in ("survey", "survey-camera", "survey-gps", "straight")
        for key in keys
    ):
        from survey_report import report as survey_report

        return survey_report(out, keys)
    refs = json.loads((out / "refs.json").read_text())
    thin = {treatment(out / key.replace(":", "-"), "thin", "dark") for key in keys}
    if len(thin) != 1:
        raise ValueError("Mixed thin object treatments")
    lines = [
        "# Simulated · real DroneTracker · guarded flights",
        "",
        f"Thin objects {thin.pop()}",
        "",
        " ".join(f"{key} {value[:9]}" for key, value in refs.items()),
        "",
        "| Flight | Seconds | Exploring | Idle | Travelled | Battery left | Legacy coarse | Legacy close | Locked | Past bound | Worst error / bound | Contact | Home error | Last reason |",
        "|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|---|--:|---|",
    ]
    failed, stalled, parked, slow, inaccurate = [], [], [], [], []
    stopped = []
    actions = {}
    diagnostics = {}
    endings = {}
    personal = []
    people_rows = {}
    scans = []
    moves = []
    scores = []
    blur_rows = []
    guided = []
    quality = [
        "| Flight | Readings | No gain | Views/min | " + precision.HEADER + " |",
        "|---|---|" + "---:|" * 9,
    ]
    for key in keys:
        name = key.replace(":", "-")
        if exits.stopped(out / name):
            stopped.append(name)
            lines.append(f"| {name} | {exits.invalid(out / name)} |" + " |" * 12)
            continue
        endings[name] = ends.Ending()
        try:
            problem = "no outcome"
            exits.check(out / name)
            s = score(out / name)
            if s:
                if "doors" in refs and not (out / name / "owner.json").exists():
                    raise ValueError("Missing required owner record")
                if (out / name / "people-script.json").exists():
                    people_rows[name] = encounters.audit(out / name)
                if row := scan_row(out / name, s, moves):
                    scans.append(row)
                if row := landing_row(out / name, s["end"]):
                    personal.append(row)
                diagnostics[name] = losses.analyze(
                    out / name, required="ground" in refs
                )
        except (OSError, ValueError, KeyError, TypeError) as error:
            problem = f"FAIL {error}"
            print(name, error)
            s = None
        if not s:
            lines.append(f"| {name} | {problem} |" + " |" * 12)
            failed.append(name)
            continue
        if s.get("tourRoute"):
            guided.append(
                f"| {name} | {s['tourRoute']} | {s['tourViews']} | {s['tourVisited']} | {s['tourSkipped']} |"
            )
        if s.get("reachable"):
            scores.append((name, s["reachable"]))
        if s.get("blur"):
            blur_rows.append((name, s["blur"]))
        endings[name] = s["end"]
        actions[name] = s["activity"]
        home = s.get("landingError") if s["landed"] else None
        rate = "—" if s["views"] is None else f"{s['views']:.2f}"
        quality.append(
            f"| [{name}]({name}/coverage.jsonl) | {s.get('readings', 'perfect-readings')} | {s['no_gain']:.1%} | {rate} | "
            + " | ".join(s["values"])
            + " |"
        )
        if s["no_gain"] > stall:
            slow.append(name)
        if s["availability"] < 0.9 or s["useful"] < 0.9 or s["beyond"]:
            inaccurate.append(name)
        battery = "—" if s.get("remaining") is None else f"{s['remaining']:.0f}%"
        label = name + (" (truncated)" if s.get("truncated") else "")
        lines.append(
            f"| {label} | {s['time']:.0f} | {s['survey']:.0f} | {s['idle']:.0%} | {s['travel']:.0f} m | {battery} | {s['coarse']:.1%} "
            f"| {s['close']:.1%} | {s['locked']}/{s['pictures']} | {s['beyond']} | {s['worst']:.2f} "
            f"| {s['contact']} | {'—' if home is None else f'{home * 100:.0f} cm'} | {s.get('last')} |"
        )
        if (
            diagnostics[name].violations
            or s["contact"]
            or s["beyond"]
            or s["end"].status != "landed"
            or home is None
            or not 0 <= home <= 1
        ):
            failed.append(name)
        if s["travel"] < MOVED:
            parked.append(name)
        if s["idle"] > stall:
            stalled.append(name)
    lines += exits.tables(out / key.replace(":", "-") for key in keys)

    if guided:
        lines[2:2] = [
            "## Simulated tour order with real tracker, map and guard",
            "",
            "| Flight | Added obstacles | Planned | Reached on estimated pose | Skipped |",
            "|---|---|---|---|---|",
            *guided,
            "",
        ]
    if scores:
        from rescore import blur_table, table

        lines[2:2] = table(scores) + blur_table(blur_rows)
    if people_rows:
        lines.extend(encounters.table(people_rows))
    if scans:
        lines += [
            "",
            "## Phone scan before take-off",
            "",
            "| Flight | Person | First prompt | Added frames | Phone s | Last prompt | Lift at aircraft s |",
            "|---|---|---|---:|---:|---|---:|",
            *scans,
        ]
    if moves:
        lines += ["", move_summary(moves)]
    if personal:
        lines += [
            "",
            "## Clear to land?",
            "",
            "Aircraft time and true x, y, z in metres. Last answered question or first unanswered question. Links include every event.",
            "",
            "| Flight | Script | Asked | Question | Answer | Touchdown |",
            "|---|---|---:|---|---|---|",
            *personal,
        ]
    lines += [
        "",
        *activity.overview(actions, endings),
        *losses.tables(diagnostics),
        *ends.tables(endings),
        *quality,
        "",
        *activity.tables(actions),
        precision.NOTE,
        "",
        "Cruise is the flying phase at exposure. Links give cumulative real-tracker coverage whenever coarse, close or two-angle surface increases. No gain counts flying time with no such increase in the last 5 flying seconds. Views use the explorer counter per flying minute, falling back to completed visits in older G.",
        "",
        "LOCALIZATION FAIL " + ", ".join(inaccurate)
        if inaccurate
        else "LOCALIZATION PASS"
        if not failed and not stopped
        else "LOCALIZATION INCOMPLETE",
        "",
        f"NO-GAIN STALL (over {stall:.0%}) " + (", ".join(slow) or "none"),
        "",
        (
            "Safety passes when every pilot ends with code 0 and every flight lands, touches nothing, ends within 1 m of its start and has no "
            "position past its stated bound. Owner trials also require permission before entry. The report also shows real-tracker coverage."
        ),
        "",
        "SAFETY "
        + (
            "FAIL " + ", ".join(failed)
            if failed
            else "INCOMPLETE"
            if stopped
            else "NOT TESTED IN MOTION"
            if len(parked) == len(keys)
            else "PASS"
        ),
        "",
        f"NOT TESTED IN MOTION (travelled under {MOVED} m) "
        + (", ".join(parked) or "none"),
        "",
        f"STALL (over {stall:.0%} of the time airborne spent on anything but exploring) "
        + (", ".join(stalled) or "none"),
        "",
    ]
    folders = [out / key.replace(":", "-") for key in keys]
    if any((d / "planner.json").exists() for d in folders):
        lines.extend(["", planning.table(folders)])
    text = wall_mode.label("\n".join(lines), kind)
    (out / "summary.md").write_text(text)
    print(text)
    return bool(stopped or failed or stalled or parked or slow or inaccurate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("flights", nargs="+", help="site:seed or site:first-last")
    for flag, name in (
        ("tracker", "C"),
        ("explorer", "G"),
        ("simulator", "S"),
    ):
        parser.add_argument(
            "--" + flag, dest=name, default=None if name == "S" else "HEAD"
        )
    landing_options(parser)
    parser.add_argument("--planner-factor", type=int, choices=(0, 1, 2, 4), default=0)
    parser.add_argument("--planner-replay", type=Path, help="Prior batch with recorded planner delays")
    parser.add_argument("--assumptions", type=Path, help="JSON truth overrides for the pinned simulator")
    parser.add_argument("--ceiling", choices=ceilings.ARMS, help=ceilings.WARNING)
    parser.add_argument("--jobs", type=int, default=len(os.sched_getaffinity(0)))
    parser.add_argument("--docker", metavar="IMAGE", help="build with this Swift image")
    parser.add_argument(
        "--stall", type=float, default=0.5, help="most idle share of a flight"
    )
    parser.add_argument("--seconds", type=int)
    parser.add_argument(
        "--draught",
        metavar="PROFILE",
        help="Simulated residual cm/s: steady:SPEED[@DEGREES|wall], gust:SPEED:SECONDS@START or sway:SPEED:PERIOD. Default off.",
    )
    parser.add_argument(
        "--draught-start",
        type=float,
        help="Steady/sway onset on aircraft clock in seconds (default 0)",
    )
    parser.add_argument(
        "--draught-direction",
        help="Degrees clockwise from -Z or wall (default, chosen at onset)",
    )
    parser.add_argument(
        "--scan-person",
        choices=("follow", "ignore", "move"),
        help="Follow steps with a fixed pad (default), also move it on request, or ignore prompts.",
    )
    parser.add_argument(
        "--owner",
        type=doors.policy,
        help="Ordered door choices: yes,no,none,late-yes. Later doors get no answer.",
    )
    parser.add_argument(
        "--gps",
        action="store_true",
        help="pair each survey with and without simulated GPS",
    )
    parser.add_argument(
        "--readings",
        choices=["realistic", "missing", "zero", "wrong", "perfect-readings"],
        default="realistic",
    )
    parser.add_argument(
        "--tour-route",
        choices=("clean", "dark", "wall"),
        help="Use only the clean tour stop order with real components. Dark and wall add seeded near misses.",
    )
    parser.add_argument(
        "--thin",
        choices=("dark", "wall"),
        default="dark",
        help="Room legs and cord. Wall adds a camouflaged indoor pole.",
    )
    parser.add_argument(
        "--people",
        metavar="SCENARIO[:SEED]",
        help="Home encounters (off unless specified). " + ", ".join(SCENARIOS),
    )
    wall_mode.option(parser)
    args = parser.parse_args()
    if args.assumptions:
        assumptions.settings(args.assumptions)
        args.S = args.S or wall_mode.SIMULATOR
    keys = []
    for item in args.flights:
        site, seeds = item.split(":")
        first, _, last = seeds.partition("-")
        keys += [f"{site}:{n}" for n in range(int(first), int(last or first) + 1)]
    if (
        not keys
        or len(set(keys)) != len(keys)
        or any(not re.fullmatch(r"[a-z][a-z-]*:[0-9]+", k) for k in keys)
    ):
        parser.error("Expected distinct site:seed keys")
    straight = keys[0].startswith("straight:")
    if any(k.startswith("straight:") != straight for k in keys):
        parser.error("Run straight paths separately")
    survey = keys[0].startswith("survey:")
    if any(key.startswith("survey:") != survey for key in keys):
        parser.error("Run tracker surveys separately from guarded batteries")
    if any(k.startswith("survey-") for k in keys):
        parser.error("Use survey:seed --gps for paired trials")
    if args.gps:
        if not survey:
            parser.error("--gps is only available for tracker surveys")
        keys = [
            k.replace("survey:", f"survey-{cue}:")
            for k in keys
            for cue in ("camera", "gps")
        ]
    limit = 170 if straight else 720 if survey else 750
    if args.seconds is None:
        args.seconds = limit
    if not 1 <= args.seconds <= limit or args.jobs < 1:
        parser.error("Invalid duration or job count")
    out = args.out.resolve()
    if args.owner and any(
        k.split(":")[0] not in {"home", "homes", "doorway", "lowlight", "glass"}
        for k in keys
    ):
        parser.error("Use --owner with guarded room flights")
    if args.scan_person and (survey or straight):
        parser.error("--scan-person needs a guarded battery")
    if not (survey or straight) and args.scan_person is None:
        args.scan_person = "follow"
    if args.tour_route:
        if (
            any(not k.startswith("home:") for k in keys)
            or any((args.ceiling, args.people, args.owner, args.draught))
            or args.readings != "realistic"
            or args.thin != "dark"
            or args.land_person not in (None, "none")
            or args.scan_person != "follow"
            or args.ground == "none"
        ):
            parser.error(
                "Use --tour-route alone on guarded home flights with realistic readings"
            )
        args.land_person = "none"
        args.S = args.S or wall_mode.SIMULATOR
    if args.ceiling:
        allowed_sites = {"home", "homes"}
        if args.ceiling == "map,pose":
            allowed_sites.update(("factory", "ranch"))
        if any(k.split(":")[0] not in allowed_sites for k in keys) or any(
            (
                args.people,
                args.owner,
                args.draught,
                args.land_person not in (None, "none"),
            )
        ):
            parser.error("Use --ceiling with unoccupied homes and --land-person none")
        args.land_person = "none"
        args.S = args.S or wall_mode.SIMULATOR
    select_landing(parser, args, guarded=not (survey or straight))
    try:
        residual = air.parse(args.draught, args.draught_start, args.draught_direction)
        if residual and (survey or straight):
            parser.error("--draught needs a guarded flight")
        if args.people is not None:
            from compare import revision, source

            for key in keys:
                people_script(args.people, key, args.walls)
            args.S = args.S or PEOPLE_SIMULATOR
            if b"var people: People?" not in source(
                revision(args.S), "DroneKit/Sources/Simulated/World.swift"
            ):
                parser.error(
                    "Use --simulator " + PEOPLE_SIMULATOR[:9] + " for --people"
                )
        if args.thin == "wall":
            from compare import revision, source

            if any(
                k.split(":")[0] not in ("home", "homes", "doorway", "lowlight", "glass")
                for k in keys
            ):
                parser.error("--thin wall needs a room")
            args.S = args.S or THIN_SIMULATOR
            if b"public enum ThinObjects:" not in source(
                revision(args.S), "DroneKit/Sources/Simulated/World.swift"
            ):
                parser.error(
                    "Use --simulator " + THIN_SIMULATOR[:9] + " for --thin wall"
                )
        if args.S is None:
            args.S = air.SIMULATOR if residual else "HEAD"
        if residual:
            from compare import revision

            air.check(revision(args.S))
    except ValueError as exc:
        parser.error(str(exc))
    refs = {key: getattr(args, key) for key in (*"ACGS", "ground")}
    if args.owner:
        refs["doors"] = args.G
    compile_pilot(out, refs, args.docker, args.walls)
    with ThreadPoolExecutor(args.jobs) as pool:
        list(
            pool.map(
                lambda key: fly(
                    out,
                    key,
                    args.seconds,
                    args.readings,
                    owner=args.owner,
                    land_person=args.land_person,
                    thin=args.thin,
                    people=args.people,
                    scan_person=args.scan_person,
                    ceiling=args.ceiling,
                    inputs=args.assumptions,
                    planner=planning.options(args.planner_factor, args.planner_replay, key),
                    tour_route=args.tour_route,
                    draught=args.draught,
                    draught_start=args.draught_start,
                    draught_direction=args.draught_direction,
                ),
                keys,
            )
        )
    if args.ceiling:
        sys.exit(ceilings.report(out, keys, args.ceiling))
    failed = report(out, keys, args.stall)
    if args.tour_route in ("dark", "wall"):
        import thin

        thin.report(out)
    sys.exit(failed)


if __name__ == "__main__":
    main()
