"""First failure per exposure. No diagnosis ever feeds the flight."""

import itertools
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path
from statistics import median

import position_notice
from evidence import EFFECTS, PASSAGES, controls, fmt, rows, scenarios
from PIL import Image, ImageDraw, ImageFont
from refusals import report as refusal_report

ROOT = Path(__file__).resolve().parents[3]
FONT = ROOT / "apps/ios/App/Drone/Fonts/InstrumentSans-SemiBold.ttf"
SIZE = 480 * 270
LABELS = {
    "packet": "Never delivered",
    "decode": "Decoder",
    "late": "Delivered too late",
    "features": "Too few corners",
    "rotation": "Turn without translation",
    **EFFECTS,
    "multiple": "Several camera effects",
    "room": "New room without landmarks",
    "texture": "Glare or repeats",
    "unknown": "Other visual rejection",
    "clearance": "Guard · clearance",
    "guard": "Guard · other",
    "usable": "Usable",
}


def features(root, path, count):
    if path.stat().st_size != count * SIZE:
        raise ValueError("Expected one complete luma plane per exposure")
    with path.open("rb") as src:
        log = subprocess.check_output([root / "features"], stdin=src)
    return [tuple(map(int, line.split())) for line in log.splitlines()]


def angle(a, b):
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    if not math.isfinite(dot):
        raise ValueError("Invalid rotation")
    return math.degrees(2 * math.acos(min(1, abs(dot))))


def classify(row, direct=False):
    if not direct:
        if row["link"]["lost"]:
            return "packet"
        if not row["decoded"]:
            return "decode"
        if row["evaluated"] - row["fix"]["time"] > 0.5:
            return "late"
    result = row["direct" if direct else "fix"]
    if not result["lock"]:
        if not direct and row.get("rescued"):
            return row["rescued"][0] if len(row["rescued"]) == 1 else "multiple"
        corners, periodic = row["rawFeatures" if direct else "features"]
        if periodic or row["glare"]:
            return "texture"
        if corners <= 25:
            return "features"
        if row["pivot"]:
            return "rotation"
        return "unknown"
    if not direct and row["reason"] not in (
        "grounded",
        "takingOff",
        "explorer",
        "landed",
    ):
        return "clearance" if row["clearance"] else "guard"
    return "usable"


def gimbal(row):
    # Signed rotation around camera X in the body frame (inverse body times camera).
    a, b, c, d = row["body"]["rotation"]
    x, y, z, w = row["camera"]["rotation"]
    tilt = math.degrees(
        2 * math.atan2(d * x - a * w - b * z + c * y, a * x + b * y + c * z + d * w)
    )
    return math.remainder(tilt, 360)


def annotate(data, raw, decoded):
    for n, (r, a, b) in enumerate(zip(data, raw, decoded, strict=True)):
        if r["n"] != n or not math.isclose(
            r["time"], 0.25 + n * 0.1, rel_tol=0, abs_tol=1e-7
        ):
            raise ValueError("Reordered or incomplete trace")
        if ("fix" in r) != (r["link"]["lost"] == 0 and r["decoded"]):
            raise ValueError("Delivery mismatch")
        if not math.isfinite(r["evaluated"]) or r["evaluated"] < r["time"]:
            raise ValueError("Invalid guard time")
        for key in ("direct", "fix"):
            if key not in r:
                continue
            sample = r[key]
            if (
                sample["lock"]
                and "bound" in sample
                and not (
                    0 < sample["bound"] < math.inf and 0 <= sample["error"] < math.inf
                )
            ):
                raise ValueError("Invalid position evidence")
        r.update(rawFeatures=a, features=b)
        window = data[max(n - 5, 0) : n + 1]
        r["yawDegrees"] = sum(
            angle(x["body"]["rotation"], y["body"]["rotation"])
            for x, y in itertools.pairwise(window)
        )
        r["cameraDegrees"] = sum(
            angle(x["camera"]["rotation"], y["camera"]["rotation"])
            for x, y in itertools.pairwise(window)
        )
        r["travel"] = sum(
            math.dist(x["body"]["position"], y["body"]["position"])
            for x, y in itertools.pairwise(window)
        )
        r["pitchStep"] = abs(
            math.remainder(gimbal(r) - gimbal(data[max(0, n - 1)]), 360)
        )
        r["pivot"] = r["cameraDegrees"] >= 3 and r["travel"] < 0.03
        r["cause"] = classify(r)
        r["directCause"] = classify(r, True)


def spells(data, key):
    seen = False
    start = None
    for n, row in enumerate(data):
        if row.get(key, {}).get("lock"):
            if start is not None:
                yield start, n
                start = None
            seen = True
        elif seen and start is None:
            start = n
    if start is not None:
        yield start, None


def loss_image(folder, row, key):
    reference = key == "direct" or "fix" not in row
    name = "raw" if reference else "decoded"
    with (folder / (name + ".gray")).open("rb") as src:
        src.seek(SIZE * row["n"])
        gray = Image.frombytes("L", (480, 270), src.read(SIZE))
    dest = folder / f"{name}-{row['n']:05d}.png"
    gray.save(dest)
    return dest.name


def sampled(key, data, field):
    if key in (*EFFECTS, "multiple"):
        return field == "cause" and "rescued" in data[0]
    if field == "directCause" and key in (
        "packet",
        "decode",
        "late",
        "clearance",
        "guard",
    ):
        return False
    return key != "room"


def table(sites):
    lines = [
        "| First cause | Home | Direct | Factory | Direct |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, label in LABELS.items():
        cells = [
            fmt(sum(r[key] == k for r in data), len(data))
            if sampled(k, data, key)
            else "—"
            for data in sites.values()
            for key in ("cause", "directCause")
        ]
        lines.append("| " + " | ".join([label] + cells) + " |")
    return lines


def motion(name, data):
    x, _, z = data[0]["body"]["position"]
    displacement = max(
        math.hypot(r["body"]["position"][0] - x, r["body"]["position"][2] - z)
        for r in data
    )
    accepted = Counter(
        r["phase"] for r in data if r["reason"] == "explorer" and r["cause"] == "usable"
    )
    phases = ", ".join(f"{p} {n}" for p, n in accepted.items()) or "none"
    report = [
        f"**{name.title()}** reached {displacement * 100:.2f} cm horizontally from the pad. Accepted explorer phases by picture — {phases}."
    ]
    for key, label in (("fix", "Chain"), ("direct", "Direct")):
        flying = [r for r in data if key in r and r["flight"] == "flying"]
        parts = []
        for fast, group in [(True, "at least 3°"), (False, "below 3°")]:
            frames = [r for r in flying if (r["pitchStep"] >= 3) == fast]
            if frames:
                missing = sum(not r[key]["lock"] for r in frames)
                parts.append(
                    f"{missing}/{len(frames)} ({missing / len(frames):.1%}) {group}"
                )
        if parts:
            report.append(f"{label} lost lock on " + " and ".join(parts) + ".")
    return report


def launch_report(data):
    probes = [r["launchProbe"] for r in data if "launchProbe" in r]
    if not probes:
        return "—"
    shaft = sum(p["expanded"] < p["rise"] for p in probes)
    clear = sum(
        p["unexpanded"] == p["rise"] and p["expanded"] < p["rise"] for p in probes
    )
    brake = sum(p["brakeTravel"] < p["brakeDistance"] for p in probes)
    both = sum(
        p["brakeTravel"] < p["brakeDistance"] and p["expanded"] < p["rise"]
        for p in probes
    )
    return f"{len(probes)} blocked · shaft short {shaft} ({clear} only with uncertainty) · braking short {brake} · both {both}"


def site_report(folder, data, result):
    name = folder.name
    n = len(data)
    if result["tracker"] != "DroneTracker":
        raise ValueError("Stand-in tracker")
    last = result["last"]
    launch = result.get("launch")
    launch_text = f"{launch:.2f} s" if launch is not None else "refused"
    report = [
        f"## {name.title()} · real DroneTracker",
        "",
        (
            f"{n} pictures over {n / 10:.1f} s. Launch {launch_text}. Last guard reason `{last}`. "
            f"Landed {result['landed']}, contact {result['contact']}, battery {result['remaining']:.1f}%, pad error {100 * result['landingError']:.2f} cm."
        ),
        f"Two-angle coarse {result['coarse']:.2%} and close {result['close']:.2%} with the real tracker."
        + (
            f" Reachable home surface {result['surface']:.2%} with the real tracker."
            if "surface" in result
            else ""
        ),
    ]
    launch_check = launch_report(data)
    if launch_check != "—":
        report.append(f"Launch checks — {launch_check}.")
    for kind in ("guard", "unknown"):
        detail = Counter(
            r["reason"] if kind == "guard" else r["fix"]["state"]
            for r in data
            if r["cause"] == kind
        )
        if detail:
            report.append(
                LABELS[kind]
                + " includes "
                + ", ".join(f"{k} {v}" for k, v in detail.items())
                + "."
            )
    overlap = Counter(
        (bool(r.get("fix", {}).get("lock")), r["direct"]["lock"]) for r in data
    )
    report.append(
        f"Both locked on {overlap[True, True]}, direct alone on {overlap[False, True]}, chain alone on {overlap[True, False]}, neither on {overlap[False, False]}."
    )
    for key, title in [("fix", "Chain"), ("direct", "Direct")]:
        locked = [r[key] for r in data if r.get(key, {}).get("lock")]
        ratios = [r["error"] / r["bound"] for r in locked]
        losses = list(spells(data, key))
        pivoted = sum(data[start]["pivot"] for start, _ in losses)
        following = sum(data[start]["yawDegrees"] >= 3 for start, _ in losses)
        report.extend(
            [
                "",
                f"### {title}",
                "",
                f"Tracker locks {fmt(len(locked), n)}. "
                + (
                    f"{sum(r > 1 for r in ratios)} beyond bound, worst error/bound {max(ratios):.3f}. "
                    if ratios
                    else ""
                )
                + f"{pivoted} of {len(losses)} loss spells followed a camera pivot and {following} followed body yaw.",
            ]
        )
        if losses:
            delays = [(end - start) / 10 for start, end in losses if end is not None]
            if delays:
                report.append(
                    f"Re-locked {len(delays)} times. Median {median(delays):.2f} s, longest completed gap {max(delays):.1f} s."
                )
            report.extend(
                [
                    "",
                    "| Picture | Time | Cause | True error | Previous fix error | Yaw / tilt-inclusive | Travel | Re-lock |",
                    "|---|---:|---|---:|---:|---:|---:|---:|",
                ]
            )
        for start, end in losses:
            r = data[start]
            fn = loss_image(folder, r, key)
            error = r.get(key, {}).get("error")
            current = f"{100 * error:.2f} cm" if error is not None else "no pose"
            last_error = data[start - 1][key]["error"]
            label = LABELS[r["cause" if key == "fix" else "directCause"]]
            relock = (
                f"{(end - start) / 10:.1f} s"
                if end is not None
                else f"none in {(n - start) / 10:.1f} s"
            )
            report.append(
                f"| [{start}]({name}/{fn}) | {r['time']:.2f} s | {label} | {current} | {100 * last_error:.2f} cm | {r['yawDegrees']:.1f}° / {r['cameraDegrees']:.1f}° | {100 * r['travel']:.1f} cm | {relock} |"
            )
    return report


def chart(root, sites):
    height = 376 + 62 * len(LABELS)
    passages = (root / "doorway.jsonl").exists()
    canvas = Image.new("RGB", (1680, height + (266 if passages else 0)), "#101719")
    draw = ImageDraw.Draw(canvas)

    def text(x, y, value, size=25, color="#f5f4f0", anchor="lm"):
        draw.text(
            (x, y),
            value,
            font=ImageFont.truetype(str(FONT), size),
            fill=color,
            anchor=anchor,
        )

    teal, rust, light = "#57d8c6", "#ffad7d", "#a7bdbf"
    text(70, 78, "Where pictures are lost", 52)
    draw.rounded_rectangle((1402, 49, 1610, 107), 29, fill="#253539")
    text(1506, 77, "Simulated", 28, anchor="mm")
    text(
        70, 150, "DroneTracker    /    First cause per picture    /    10 Hz", 26, light
    )
    text(1610, 150, "—   Untested", 23, light, "rm")
    text(70, 239, "Share of pictures", 28, light)
    for idx, (name, data) in enumerate(sites.items()):
        x = 540 + idx * 550
        text(x, 223, name.title(), 35)
        text(x + 500, 223, f"{len(data)}   /   {len(data) / 10:.1f} s", 25, light, "rm")
        text(x, 271, "Chain", 23, teal)
        text(x + 268, 271, "Direct", 23, rust)
    for i, (key, label) in enumerate(LABELS.items()):
        y = 336 + i * 62
        draw.line((70, y - 31, 1610, y - 31), fill="#263539")
        text(70, y, label, 26)
        for j, data in enumerate(sites.values()):
            for k, (arm, color) in enumerate((("cause", teal), ("directCause", rust))):
                x = 540 + j * 550 + k * 268
                if not sampled(key, data, arm):
                    text(x + 231, y, "—", 23, light, "rm")
                    continue
                frac = sum(r[arm] == key for r in data) / len(data)
                draw.rounded_rectangle((x, y - 7, x + 136, y + 7), 7, fill="#29373a")
                if frac:
                    draw.rectangle((x, y - 7, x + 136 * frac, y + 7), fill=color)
                text(
                    x + 231,
                    y,
                    f"{frac:.1%}" if frac else "0",
                    23,
                    color if frac else light,
                    "rm",
                )
    if passages:
        draw.line((70, height - 28, 1610, height - 28), fill="#405253")
        text(70, height + 27, "Prescribed paths", 34)
        text(540, height + 27, "Raw pictures", 24, light)
        text(888, height + 27, "No lock", 24, light)
        text(1260, height + 27, "Beyond bound / locks", 24, light)
        for index, (key, label) in enumerate(PASSAGES.items()):
            data = [s for s in rows(root / f"{key}.jsonl") if s["region"]]
            locks = [s for s in data if s["lock"]]
            over = sum(s["error"] > s["bound"] for s in locks)
            missed = len(data) - len(locks)
            y = height + 93 + index * 57
            text(70, y, label.split(" · ")[0], 26)
            text(540, y, f"{len(data)}   /   {len(data) / 10:.1f} s", 25)
            text(
                888,
                y,
                f"{missed}   /   {missed / len(data):.1%}",
                25,
                rust if missed else light,
            )
            text(1260, y, f"{over}   /   {len(locks)}", 25, rust if over else light)
    canvas.save(root / "loss.png")


def retrospective(root):
    report = []
    for name in ("fourteen", "eighth"):
        recorded = root / (name + "-samples.jsonl")
        replay = root / (name + ".jsonl")
        if not recorded.exists() or not replay.exists() or not replay.stat().st_size:
            continue
        data = rows(recorded)
        controls = rows(replay)
        locks = {s["id"] for s in data if s["state"] == "locked"}
        all_ids = {s["id"] for s in data}
        recovered = {s["id"] for s in controls if s["lock"]}
        if not all_ids <= {s["id"] for s in controls}:
            raise ValueError("Replay exposure mismatch")
        stale = [s for s in data if s["reason"] == "stale"]
        gap = max(b["time"] - a["time"] for a, b in itertools.pairwise(data))
        report.append(
            f"- {name.title()} had {len(controls) - len(data)}/{len(controls)} missing, longest receipt gap {gap:.2f} s and {len(stale)} stale decisions ({sum(s['state'] != 'locked' for s in stale)} without lock). "
            f"Locks changed from {len(locks)} to {len(recovered)}. Replay gained {len(recovered - all_ids)} missing and {len((recovered & all_ids) - locks)} previously unregistered pictures, losing {len(locks - recovered)} previous locks."
        )
    if not report:
        return []
    return [
        "## Wall-clock controls",
        "",
        "Battery one only. Replay decodes the identical HEVC units, verifies each SHA-256 and submits every exposure at aircraft time with its simulator telemetry. This removes host delivery gaps and adapter timing and quantisation together. It cannot undo path changes caused by stalls or isolate CPU load from protocol behaviour.",
        "",
    ] + report


def main(root):
    sites = {}
    detail = []
    centre = root / "factory-centre"
    disabled = root / "disabled.txt"
    without = disabled.read_text().strip() if disabled.exists() else ""
    names = ["home", "factory"]
    if (centre / "outcome.json").exists():
        names.append("factory-centre")
    for name in names:
        folder = root / name
        data = rows(folder / "trace.jsonl")
        outcome = json.loads((folder / "outcome.json").read_text())
        if not data or len(data) >= 7500 or outcome.get("truncated"):
            raise ValueError("Missing or incomplete flight")
        raw = features(root, folder / "raw.gray", len(data))
        decoded = features(root, folder / "decoded.gray", len(data))
        if name == "home":
            camera = controls(folder, data)
        annotate(data, raw, decoded)
        with (root / (name + ".jsonl")).open("w") as f:
            for row in data:
                print(json.dumps(dict(row, positionWarning=position_notice.WARNING), allow_nan=False, separators=(",", ":")), file=f)
        detail.extend(
            [f"{name.title()} handoff — {outcome.get('delivery', 'legacy')}", ""]
        )
        if "delivery" in outcome or any("air" in row for row in data):
            refusal_report(folder, data, loss_image)
            detail.extend(
                [f"[{name.title()} refusal table and geometry]({name}/refusals.md)", ""]
            )
        if name == "factory-centre":
            initial = Counter(r["cause"] for r in data)
            detail.append("### Factory centre preflight · additional control")
            detail.append("")
            detail.append(
                ", ".join(
                    f"{LABELS[k]} {fmt(v, len(data))}" for k, v in initial.items()
                )
                + ". Raw locks "
                + str(sum(r["direct"]["lock"] for r in data))
                + ". See factory-centre.jsonl."
            )
            detail.append("")
            continue
        sites[name] = data
        detail.extend(site_report(folder, data, outcome) + [""])
    passages = scenarios(root)
    chart(root, sites)
    source = root / "source.txt"
    revision = source.read_text().strip() if source.exists() else "current checkout"
    lines = [
        "# Simulated · DroneTracker loss audit",
        "",
        "Replay format — home.jsonl and factory.jsonl contain one exposure per line in order, seed 2. Read 129600 bytes at n × 129600 in SITE/raw.gray or SITE/decoded.gray (480×270, Y8, row major). Initialise DroneTracker with Site(name).spin().padSpin and SimulatedWorld.profile, lens SimulatedWorld.lens. For direct, pass time and rawTelemetry. For the chain, skip absent fix, pass fix.time and telemetry. Call takeDepth after each track. Never feed body or camera truth to tracking. World axes are right, up, back in metres, rotations xyzw. The link fields are milliseconds except packet counts. In paired runs, rescued and lostWithout name the disabled effects that gained or lost lock on this exposure. The matching home/without-EFFECT.jsonl rows use n and time, submitted for the delivery mask, and lock, state, error and bound as in fix. Ignore tracker fields when submitted is false. Passage files use the same schema with region for the tested condition and distance in metres to the nearest obstacle. features and rawFeatures are pairs of corner count and periodicity flag. pitchStep is the absolute gimbal change in degrees since the preceding exposure. fix.error is Euclidean truth error at exposure, sigma the reported error and bound the age-zero position bound, in metres. reason and sticks are the guard decision at evaluated, not necessarily active at exposure.",
        "",
        f"Flight sources — {revision}. Disabled camera effects — {without or 'none'}.",
        "",
        "![Simulated loss chart](loss.png)",
        "",
        "Count · share of pictures · seconds at 10 Hz. Includes preflight and descent. Direct is an independent real tracker on identical raw exposures, without transport, codec or guard. Its usable count means lock only. Chain usability also requires guard acceptance. A dash marks an untested condition. A zero counts no observed failures under this classification. See the separate prescribed passages for glass, a new room and low light.",
        "",
        *table(sites),
        "",
        *camera,
        *passages,
        "## Camera motion",
        "",
        "Flying exposures only, grouped by absolute gimbal pitch change per 100 ms. Chain excludes undelivered pictures. These are associations on one shared path, not controlled changes in speed.",
        "",
        *motion("home", sites["home"]),
        "",
        *motion("factory", sites["factory"]),
        "",
        *retrospective(root),
        "",
        *detail,
        "",
        "## Method",
        "",
        "Both arms use the real tracker. Earlier ScanSim coverage came from a stand-in tracker. Here only the decoded arm drives the real explorer and FlightGuardCore. One full 720 s battery is available. The first landing ends the run, including early safety returns. The factory centre pad is at (0, 0). The separate aisle attempt starts at (2, −5) m, facing the first machine inside the 5 m spin range. No forced continuation. A preflight refusal is not a flight.",
        "",
        "Assumptions, not iPhone measurements — 480×270 at 10 Hz as in the loopback fixture, capture plus encode 30 ms, radio 40 ±15 ms, phone decode 8 ms, phone tracking 32 ±8 ms. Uniform integer jitter, independent 0.1% residual loss per 1250-byte payload, one missing packet discards that IDR. Physical HEVC round-trip even for omitted frames, no predictive dependencies. Arrival supplies the picture timestamp as in the adapter. The guard sees results on its next 50 ms tick. SimulatedDrone provides 40 ms delayed telemetry. Host time contributes nothing.",
        "",
        "Simulated camera assumptions, uncalibrated — 12 ms top-to-bottom readout, indoor shutter 1/120 s, outdoors 1/800 s, dim 1/30 s. Five midpoint samples in linear light over constant flow from consecutive rendered views. Gamma 2. Dim light provides 2% signal after shutter. Gain targets mean code 112 with 0.4 s adaptation, limited to 0.5–4×. Seeded shot and read noise assume 4096 electrons at white and 4 electrons RMS read. No occlusion fill or measured Neo 2 calibration. See sensor per exposure for shutterMS, readoutMS, gain, light, noise, mean and maximum smearPixels and skewPixels.",
        "",
        "Priority — missing packets, decode, guard age over 0.5 s, failed registration, clearance, other guard reason, usable. Grounded and takingOff with lock count as accepted. A stale decision alone does not imply lateness. Clearance is a diagnostic proxy for blocked decisions where the static body with the guard buffer fits 1 mm of map travel but its stationary uncertainty sweep does not. It cannot exclude simultaneous constraints. Where present, launchProbe separately tests the full rise with body and buffer, then with stationary uncertainty, and the stop implied by visual velocity. Tests omit additional drift and spread. Short travel identifies insufficient mapped space even with that smaller sweep. Neither success nor failure affects decisions.",
        "",
        "Visual attribution is diagnostic. First check paired camera recoveries where measured. Then check C's periodic detector and simulated glare, then at most 25 BRIEF corners (C requires confidence above 0.5, support divided by 50), then at least 3° of view rotation under 3 cm travel in the preceding 0.5 s. Glass and doorway passages are tested separately. The autonomous texture row measures glare or periodicity only. Remaining failures stay unresolved. A spell starts at the first missing lock after a lock, including a missing packet, and ends on the next lock. Yaw uses the same 3° window. Loss links show decoded luma, or raw for a missing picture. No pose means no measurable error.",
        "",
    ]
    (root / "loss.md").write_text(position_notice.markdown("\n".join(lines)))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
