"""One Simulated mission. No server, credentials, paid model or GPU."""

import argparse
import json
import re
import subprocess
import sys
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path

import position_notice
import batch
import wall_mode


def lines(path):
    with path.open() as f:
        for line in f:
            yield json.loads(line)


def prescription(sentence):
    reply = delay = None
    for record in lines(batch.HERE / "recordings.jsonl"):
        # The prompt log is truncated. Match only the exact first string field.
        if record["in"].startswith('{"instruction":' + json.dumps(sentence) + ","):
            reply = record["out"]
        if record["out"] == {"action": "ask", "ids": ["b"]}:
            delay = record["ms"] / 1000
    if (
        reply is None
        or delay is None
        or reply.get("direction") not in ("W", "S")
        or reply
        != {
            "ids": ["lot"],
            "action": "side",
            "direction": reply["direction"],
            "exclude": [],
            "detail": "standard",
            "lower": None,
        }
    ):
        raise ValueError(
            "No recorded instruction. Try 'Do the west half of the parcel'"
        )
    return {"instruction": sentence, "direction": reply["direction"], "latency": delay}


def indices(folder, shots):
    selected = []
    for pose in lines(folder / "poses.jsonl"):
        n = pose["n"]
        if (
            type(n) is not int
            or not 0 <= n < len(shots)
            or (selected and n <= selected[-1])
            or not shots[n]["delivered"]
            or not 0 <= pose["bound"] < 0.30
        ):
            raise ValueError("Unregistered capture")
        selected.append(n)
    return selected


def remux(folder, shots, selected):
    """One IDR per picture. Preserve gaps and never generate a replacement frame."""
    import av

    path = folder / "rgb.mov"
    times = [Fraction(n - selected[0], 10) for n in selected]
    with (
        av.open(str(folder / "camera.hevc"), format="hevc") as source,
        av.open(str(path), "w") as dest,
    ):
        stream = source.streams.video[0]
        stream.thread_count = 1
        track = dest.add_stream_from_template(stream)
        track.time_base = Fraction(1, 10)
        chosen = set(selected)
        packets = (p for p in source.demux(stream) if p.size)
        for n, (shot, packet) in enumerate(zip_longest(shots, packets)):
            if (
                not shot
                or packet is None
                or not packet.is_keyframe
                or shot["n"] != n
                or packet.size != shot["bytes"]
                or abs(shot["time"] - shots[0]["time"] - n / 10) > 1e-6
            ):
                raise ValueError(f"Camera mismatch at {n}")
            if n in chosen:
                packet.stream = track
                packet.time_base = Fraction(1, 10)
                packet.pts = packet.dts = n - selected[0]
                packet.duration = 1
                dest.mux(packet)
    with av.open(str(path)) as movie:
        movie.streams.video[0].thread_count = 1
        if [frame.pts * frame.time_base for frame in movie.decode(video=0)] != times:
            raise ValueError("HEVC presentation times disagree with registered poses")


def finish(folder, pilot, failed):
    outcome = json.loads((folder / "outcome.json").read_text())
    shots, actions = [], []
    for row in lines(folder / "events.jsonl"):
        if "n" in row:
            shots.append(row)
        if "action" in row:
            actions.append(row["action"])
    selected = indices(folder, shots)
    complete = outcome["landed"] and not outcome["truncated"]
    archive = None
    if selected:
        remux(folder, shots, selected)
        archive = "capture.hexcap" if complete else "prefix.hexcap"
        subprocess.run([pilot, "pack", folder, archive], check=True)
    result = {
        "simulated": True,
        "walls": wall_mode.read(folder),
        "tracker": "real DroneTracker",
        "readings": outcome["readings"],
        "seconds": outcome["time"],
        "landed": complete,
        "truncated": outcome["truncated"],
        "end": outcome["last"],
        "contact": outcome["contact"],
        "questions": actions,
        "coarse": outcome["coarse"],
        "close": outcome["close"],
        "surface": outcome.get("surface"),
        "pictures": len(shots),
        "registered": len(selected),
        "archive": archive,
        "passed": bool(not failed and complete and selected and "scan" in actions),
    }
    result["positionWarning"] = position_notice.WARNING
    (folder / "journey.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("flight", help="home:7, factory:2 or ranch:1")
    for key in ("tracker", "explorer", "simulator"):
        parser.add_argument("--" + key, default="HEAD")
    parser.add_argument("--layout", choices=range(8), type=int, default=1)
    batch.landing_options(parser)
    parser.add_argument("--mission", default="Do the west half of the parcel")
    parser.add_argument("--seconds", type=int, default=750)
    parser.add_argument("--film", action="store_true")
    wall_mode.option(parser)
    args = parser.parse_args()
    if (
        not re.fullmatch(r"(home|factory|ranch):[0-9]+", args.flight)
        or (args.layout != 1 and not args.flight.startswith("home:"))
        or not 1 <= args.seconds <= 750
    ):
        parser.error("Invalid flight, layout or seconds")
    batch.select_landing(parser, args, guarded=True)
    script = prescription(args.mission)
    out = args.out.resolve()
    batch.compile_pilot(
        out,
        {
            "A": args.A,
            "C": args.tracker,
            "G": args.explorer,
            "S": args.simulator,
            "ground": args.ground,
        },
        None,
        args.walls,
    )
    story = out / "mission.json"
    with story.open("x") as f:
        json.dump(script, f)
    folder = batch.fly(
        out,
        args.flight,
        args.seconds,
        story=story,
        layout=args.layout,
        land_person=args.land_person,
    )
    failed = batch.report(out, [args.flight], 0.35)
    if not (folder / "outcome.json").exists():
        sys.exit(f"Flight failed. See {folder}/worker.log")
    result = finish(folder, out / "pilot", failed)
    if args.film:
        subprocess.run([sys.executable, batch.HERE / "reel.py", folder], check=True)
    return int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main())
