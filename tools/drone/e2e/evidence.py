"""Paired camera experiments. Only the unmodified arm can drive a flight."""

import json
import math

EFFECTS = {
    "blur": "Motion blur",
    "rolling": "Rolling shutter",
    "exposure": "Auto exposure",
    "noise": "Shot and read noise",
}
PASSAGES = {
    "doorway": "New room · doorway closed during spin",
    "glass": "Glass wall · centre ray hits glass",
    "lowlight": "Low light · 2% signal",
}


def rows(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


def fmt(count, size):
    return f"{count} · {count / size:.1%} · {count / 10:.1f} s"


def validate(sample, n):
    if sample["n"] != n or not math.isclose(
        sample["time"], 0.25 + n * 0.1, rel_tol=0, abs_tol=1e-7
    ):
        raise ValueError("Unpaired camera exposure")
    if not all(math.isfinite(x) for x in sample["sensor"].values()):
        raise ValueError("Nonfinite camera measurement")
    if type(sample["lock"]) is not bool or type(sample["submitted"]) is not bool:
        raise ValueError("Invalid camera state")
    if sample["lock"] and not (
        sample["submitted"]
        and 0 < sample["bound"] < math.inf
        and 0 <= sample["error"] < math.inf
    ):
        raise ValueError("Invalid camera lock")


def pair(data, arms):
    if set(arms) != {"none", *EFFECTS} or any(
        len(a) != len(data) for a in arms.values()
    ):
        raise ValueError("Incomplete camera controls")
    for n, r in enumerate(data):
        f = r.get("fix")
        for name, arm in arms.items():
            s = arm[n]
            validate(s, n)
            if s["submitted"] != (f is not None) or s["time"] != r["time"]:
                raise ValueError("Camera delivery changed")
            if name == "none":
                if s["sensor"] != r["sensor"] or (
                    f
                    and any(
                        s.get(k) != f.get(k)
                        for k in ("state", "lock", "error", "bound")
                    )
                ):
                    raise ValueError(f"All-on replay diverged at exposure {n}")
            elif {
                "blur": s["sensor"]["smearPixels"],
                "rolling": s["sensor"]["readoutMS"],
                "exposure": s["sensor"]["gain"] - 1,
                "noise": s["sensor"]["noise"],
            }[name]:
                raise ValueError("Unexpected sensor configuration")
        r["rescued"] = [
            key for key in EFFECTS if f and not f["lock"] and arms[key][n]["lock"]
        ]
        r["lostWithout"] = [
            key for key in EFFECTS if f and f["lock"] and not arms[key][n]["lock"]
        ]


def controls(folder, data):
    if not any(folder.glob("without-*.jsonl")):
        return []
    pair(
        data, {key: rows(folder / f"without-{key}.jsonl") for key in ("none", *EFFECTS)}
    )
    delivered = [r for r in data if "fix" in r]
    if not delivered:
        raise ValueError("No paired exposures")
    sensors = [r["sensor"] for r in delivered]
    motion = sum(s["smearPixels"] > 0.01 for s in sensors)
    skew = sum(s["skewPixels"] > 0.01 for s in sensors)
    gains = [s["gain"] for s in sensors]
    report = [
        "## Home · camera controls",
        "",
        f"The all-on replay matched state, lock, error and bound on all {len(delivered)} submitted pictures. Each replay uses the original spin and path, changing one camera setting before HEVC. Timing, packet omissions and telemetry stay fixed. The tracker retains history across pictures. Recoveries can overlap and do not predict a new flight.",
        "",
        f"Motion above 0.01 px affected {motion} exposures during the shutter and {skew} during row readout. Peak blur {max(s['smearPixels'] for s in sensors):.2f} px, peak row shift {max(s['skewPixels'] for s in sensors):.2f} px. Gain {min(gains):.2f}–{max(gains):.2f}×. Noise active on {sum(s['noise'] for s in sensors)} exposures.",
        "",
        "| Disabled | Recovered lock · share of submitted · seconds | Lost lock · share of submitted · seconds |",
        "|---|---:|---:|",
    ]
    for k, name in EFFECTS.items():
        values = [
            fmt(sum(k in r[a] for r in delivered), len(delivered))
            for a in ("rescued", "lostWithout")
        ]
        report.append(f"| {name} | {values[0]} | {values[1]} |")
    report.extend(
        [
            "",
            "The first-cause table counts each recovered picture once. Multiple recoveries share a separate row. A dash means untested. The direct stream and factory have no paired camera ablations.",
            "",
        ]
    )
    return report


def passage_stats(data, key):
    for n, s in enumerate(data):
        validate(s, n)
        if not s["submitted"] or (n >= 30 and not 0 < s["distance"] < math.inf):
            raise ValueError("Invalid passage")
    region = [s for s in data if s["region"]]
    if len(data) != 150 or not 0 < len(region) < len(data):
        raise ValueError("Passage missed its region")
    if key == "lowlight" and any(
        (s["sensor"]["light"] == 0.02) != s["region"] for s in data
    ):
        raise ValueError("Missing low light")
    locked = [s for s in region if s["lock"]]
    missed = sum(not s["lock"] and not s["region"] for s in data)
    over = sum(s["error"] > s["bound"] for s in locked)
    worst = "—"
    if locked:
        peak = max(locked, key=lambda r: r["error"] / r["bound"])
        worst = f"{peak['error'] * 100:.2f} / {peak['bound'] * 100:.2f} cm ({peak['error'] / peak['bound']:.2f}×) · {peak['n']}"
    return {
        "Pictures in region": str(len(region)),
        "Without lock": fmt(len(region) - len(locked), len(region)),
        "Beyond bound / locks": f"{over} / {len(locked)}",
        "Worst error / bound · picture": worst,
        "Without lock outside": f"{missed} / {len(data) - len(region)}",
    }


def scenarios(root):
    if not any((root / f"{key}.jsonl").exists() for key in PASSAGES):
        return []
    report = [
        "## Prescribed passages · raw DroneTracker",
        "",
        "Separate 15 s lockstep camera flights, outside the autonomous counts. The phone spin precedes motion. These use raw frames and delayed simulated motion telemetry. No codec, guard commands or autonomous entry. Region membership records exposure to a condition, not proof of cause.",
        "",
        "| Condition exercised | In region | Without lock · share in region · seconds | Beyond bound / locks | Worst error / bound · picture | Without lock outside |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, label in PASSAGES.items():
        data = rows(root / f"{key}.jsonl")
        values = " | ".join(passage_stats(data, key).values())
        report.append(f"| [{label}]({key}.jsonl) | {values} |")
    return report + [""]
