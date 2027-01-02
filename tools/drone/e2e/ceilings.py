"""Simulated sensor, controller and tour comparisons. Never award ordinary safety gates."""

import json
import math
from collections import Counter

import position_notice
import exits

WARNING = "CEILING, not a result"
MATRIX = ("map", "pose", "map,pose", "all", "tour")
SPLIT = ("distance-stated", "distance-tight", "distance-holes")
ARMS = (*MATRIX, "distance", "mappose", *SPLIT)


def label(arm):
    return f"{WARNING} · {arm}" + (" · UNSAFE" if arm == "distance-tight" else "")


def seal(folder, arm, proof=None):
    suffix = "" if proof is None else f" · UPPER LIMIT · proofs {proof} s"
    """Label ancillary outputs too. The pilot labels ticks and outcome at source."""
    for file in folder.glob("*.json"):
        if file.stem in ("outcome", "ceiling"):
            continue
        value = json.loads(file.read_text())
        if not isinstance(value, dict):
            value = {"value": value}
        file.write_text(json.dumps(dict(value, ceiling=label(arm) + suffix)) + "\n")
    veto = folder / "veto.jsonl"
    if veto.exists():
        rows = [
            dict(json.loads(row), ceiling=label(arm) + suffix)
            for row in veto.read_text().splitlines()
        ]
        veto.write_text("".join(json.dumps(row) + "\n" for row in rows))


def measure(folder, arm):
    out = json.loads((folder / "outcome.json").read_text())
    if "upperLimit" in out:
        raise ValueError("UPPER LIMIT has a separate report")
    expected = label(arm) if arm else None
    if out.get("ceiling") != expected:
        raise ValueError(f"Mixed arms in {folder}")
    previous = None
    seconds = Counter()
    refusals = Counter()
    details = Counter()
    distance = 0.0
    last_n = -1
    yaw = rate = lag = 0.0
    reason = None
    reached = None
    with (folder / "ticks.jsonl").open() as ticks:
        for i, line in enumerate(ticks):
            t = json.loads(line)
            if t.get("ceiling") != expected or t["i"] != i:
                raise ValueError(f"Invalid tick {i} in {folder}")
            if t.get("n") is not None:
                last_n = max(last_n, t["n"])
            if t.get("returnReason"):
                reason = t["returnReason"]
            if t["coarse"] >= 0.90 and reached is None:
                reached = t["time"]
            # The base keeps the legacy schema. Reproduce the 100 Hz turn filter
            # of f302b3e0a for base only. Ceiling ticks log body yaw directly.
            if previous:
                dt = t["time"] - previous["time"]
                if not 0 < dt < 0.051:
                    raise ValueError("Non-contiguous control clock")
                if previous["flight"] == "flying" and previous["action"] == "none":
                    for _ in range(5):
                        lag += (previous["sticks"]["turn"] - lag) * (0.01 / 0.075)
                        rate += (lag - rate) * (0.01 / 0.12)
                        yaw += rate * 0.01
                distance += math.dist(previous["truth"], t["truth"])
                if previous["flight"] != "grounded" or previous["action"] == "takeOff":
                    angle = math.remainder(
                        t.get("trueYaw", yaw) - previous["yaw"], math.tau
                    )
                    if math.hypot(*previous["rate"]) > 0.05:
                        seconds["moving"] += dt
                    elif abs(angle / dt) > 0.01:
                        seconds["turning"] += dt
                    else:
                        seconds["hovering"] += dt
                cause = previous["reason"]
                if cause not in ("explorer", "grounded", "takingOff", "landed"):
                    refusals[cause] += dt
                    for detail in set(previous["causes"]):
                        details[detail] += dt
            t["yaw"] = t.get("trueYaw", yaw)
            previous = t
    if previous is None or abs(previous["time"] - out["time"]) > 1e-6:
        raise ValueError(f"Incomplete ticks in {folder}")
    end = "cutoff" if out["truncated"] else "landed" if out["landed"] else "no launch"
    trigger = (
        out.get("tourEnd")
        or ("battery return" if out.get("reserveReturn") else reason)
        or out["last"]
    )
    safe = (
        arm != "distance-tight"
        and out["landed"]
        and not out["contact"]
        and (out.get("remaining") or 0) >= 20
        and out.get("landingError", 0) <= 1
    )
    union = out.get("union", out)
    number = union.get("batteries", 1)
    sealed = out.get("sealedCells")
    bound = None if sealed is None else 1 - sealed / out["room"]["homeCells"]
    if bound is not None and out["coarse"] > bound + 1e-9:
        raise ValueError("Coverage exceeds visible denominator")
    return {
        "ceiling": label(arm or "base control"),
        "flight": folder.name,
        "reachable": out.get("reachable"),
        "blur": out.get("blur"),
        "coarse": out["coarse"],
        "close": out["close"],
        "surface": out["surface"],
        "room": out["room"],
        "metres": distance,
        **{k: round(seconds[k], 3) for k in ("moving", "turning", "hovering")},
        "refusals": {k: round(v, 3) for k, v in refusals.items()},
        "conditions": {k: round(v, 3) for k, v in details.items()},
        "pictures": out.get("shots", last_n + 1),
        "batteries": int(out.get("launch") is not None),
        "remaining": out.get("remaining"),
        "contact": out["contact"],
        "ended": f"{end} ({trigger})",
        "first90": reached,
        "embedded": sealed,
        "coarseUpperBound": bound,
        "cumulative": out.get("union"),
        "batteriesTo90": number if safe and union["coarse"] >= 0.90 else None,
        "room90": 1 if safe and out["room"]["coarse"] >= 0.90 else None,
        "surface90": number if safe and union["surface"] >= 0.90 else None,
        "skipped": out.get("tourSkipped"),
    }


def report(root, keys, arm):
    rows = []
    lines = [
        "# " + label(arm or "base control"),
        "",
        "Times in seconds. Refusals overlap motion. Room uses the frozen scorer outline. See the JSON for overlapping conditions.",
        "",
        "| Home | Legacy coarse | Legacy close | Legacy room coarse | Legacy room close | Legacy surface | m | Moving | Turn only | Hover | Refusals | Pictures | Batteries | Left % | Contact | End | Batteries to 90% | Room 90% | 3D 90% | Coarse cap |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for key in keys:
        folder = root / key.replace(":", "-")
        if why := exits.invalid(folder):
            rows.append(
                {
                    "ceiling": label(arm or "base control"),
                    "flight": folder.name,
                    "invalid": why,
                }
            )
            lines.append(f"| {key} | {why} |" + " |" * 18)
            continue
        v = measure(folder, arm)
        rows.append(v)
        refusals = (
            ", ".join(f"{k} {t:.2f}" for k, t in sorted(v["refusals"].items())) or "—"
        )
        room = v["room"]
        cap = v["coarseUpperBound"]
        bound = "—" if cap is None else f"{cap:.2%}"
        need = (
            "impossible"
            if cap is not None and cap < 0.90
            else v["batteriesTo90"] or "unproven"
        )
        lines.append(
            f"| [{key}]({folder.name}/outcome.json) | {v['coarse']:.2%} | {v['close']:.2%} | "
            f"{room['coarse']:.2%} | {room['close']:.2%} | {v['surface']:.2%} | {v['metres']:.2f} | "
            f"{v['moving']:.2f} | {v['turning']:.2f} | {v['hovering']:.2f} | {refusals} | "
            f"{v['pictures']} | {v['batteries']} | {v['remaining']} | {v['contact']} | {v['ended']} | "
            f"{need} | {v['room90'] or 'unproven'} | {v['surface90'] or 'unproven'} | {bound} |"
        )
    if arm in SPLIT:
        contacts = sum(bool(v.get("contact")) for v in rows)
        valid = sum("invalid" not in v for v in rows)
        lines.append(f"\nContacts in {contacts} of {valid} recorded flights.")
        if arm == "distance-tight":
            lines.append(
                "UNSAFE · Understated distance error. Diagnostic only. No targets awarded."
            )
    scores = [(v["flight"], v["reachable"]) for v in rows if v.get("reachable")]
    if scores:
        from rescore import blur_table, table

        lines[2:2] = table(scores) + blur_table(
            [(v["flight"], v["blur"]) for v in rows if v.get("blur")]
        )
    (root / "ceiling-report.json").write_text(
        json.dumps(position_notice.records(rows), indent=2, allow_nan=False) + "\n"
    )
    lines += exits.tables(root / key.replace(":", "-") for key in keys)
    text = position_notice.markdown("\n".join(lines) + "\n")
    (root / "ceiling.md").write_text(text)
    print(text, flush=True)
    return any("invalid" in v or v["contact"] or not v["batteries"] for v in rows)
