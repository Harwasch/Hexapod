"""Audit every 50 ms decision. Simulated truth is used only for scoring."""

import json
import math
import sys
from collections import Counter, defaultdict
from itertools import groupby, pairwise
from pathlib import Path

import position_notice
from direction import cases
from loss import FONT
from PIL import Image, ImageDraw, ImageFont

DT = 0.05
ARMS = {"a": "Original", "b": "Settle", "c": "Transition", "d": "Both"}
BLOCKS = {"blocked", "stale", "locked", "silent", "velocityConflict", "recovering"}


def size(v):
    return math.hypot(*v)


def translating(t):
    return any(t["sticks"][k] != 0 for k in ("forward", "up", "right"))


def rejects(wish, velocity):
    if not velocity or size(velocity) <= 0.03 or not size(wish):
        return False
    return sum(x * y for x, y in zip(wish, velocity, strict=True)) < size(
        velocity
    ) * size(wish) * math.cos(0.1)


def refusal(t):
    if t["landing"] or t["reason"] not in BLOCKS or translating(t):
        return None
    if t["reason"] == "stale" and not t["lock"]:
        return "no fix"
    return next(iter(t["causes"]), t["reason"])


def activity(t):
    if t["landing"]:
        return "landing · " + (t.get("help") or t["reason"])
    cause = refusal(t)
    if cause:
        return "refused · " + cause
    if translating(t):
        return "translation"
    if t["pad"]:
        return "pad inspection"
    if t["seeking"]:
        return "reacquisition"
    if t["waiting"] and t["phase"] == "hover":
        return "settling"
    if t["sticks"]["turn"] != 0:
        return "turn only"
    if t["returning"]:
        return "return hold"
    if t["confidence"] < 0.75:
        return "weak hold"
    return "other hold"


def transition_top(t):
    """Necessary ceiling from cb98ff9ed Transition.swift, optimistic lower bound.

    Omit height discrepancy and any additional FC age. Never authorize a move.
    """
    elapsed = t["time"] - t["stamp"] + 0.085
    errors = 3 * max(0.01, t["velocityError"]) + 0.03
    powered = elapsed + 0.70
    horizon = powered + 0.6 / (0.75 * 1.2)
    return (
        t["estimate"][1]
        + 0.06
        + 0.08
        + t["bound"]
        + errors * elapsed
        + 0.60 * powered
        + 0.20
        + (0.45 + errors) * horizon
    )


def compare_guards(baseline, transition):
    """Compare command streams up to first measured divergence."""
    for old, new in zip(baseline, transition, strict=False):
        if (old["action"], old["sticks"]) != (new["action"], new["sticks"]):
            return {
                "i": new["i"],
                "time": new["time"],
                "before": old["reason"],
                "after": new["reason"],
                "sameTruth": old["truth"] == new["truth"],
                "sameWish": old["wish"] == new["wish"],
                "visual": new.get("visual"),
                "controller": new.get("controller"),
                "sigma": new.get("velocityError"),
            }
    if len(baseline) != len(transition):
        return {"i": min(len(baseline), len(transition)), "after": "duration"}
    return None


def trace(folder):
    data = []
    picture = 0
    with (folder / "ticks.jsonl").open() as f:
        for i, line in enumerate(f):
            t = json.loads(line)
            if t["i"] != i or not math.isclose(t["time"], 0.25 + i * DT, abs_tol=1e-7):
                raise ValueError(f"Tick mismatch at {i}")
            if "n" in t:
                if t["n"] != picture or not -0.1 <= t["telemetryLag"] <= DT + 1e-7:
                    raise ValueError(f"Bad telemetry pairing at {picture}")
                if not 0.10 - 1e-7 <= t["pictureLag"] <= 0.15 + 1e-7:
                    raise ValueError("Unexpected exposure delay")
                picture += 1
            if not all(math.isfinite(x) for x in [*t["truth"], *t["rate"], t["gap"]]):
                raise ValueError("Nonfinite truth")
            if "allowance" in t and not (
                math.isfinite(t["allowance"])
                and t["allowance"] > 0
                and 0 <= t["error"] < math.inf
            ):
                raise ValueError("Invalid fix")
            data.append(t)
    if not data or not picture:
        raise ValueError("No exposure")
    return data


def decision_end(data, result):
    if "launch" not in result:
        return "no launch"
    trigger = next(
        (t for t in data if t["landing"] or t["action"] in ("land", "forceLand")), None
    )
    if not result["landed"]:
        return "window" if result["truncated"] else "unknown"
    if not trigger:
        return "aircraft"
    cause = trigger["reason"]
    if cause == "battery":
        cause = "no return budget" if "budget" not in trigger else "reserve"
    if cause == "explorer":
        cause = "requested"
    if trigger.get("help") == "landingSiteUnverified":
        cause += " · unverified"
    return cause + " → landed"


def summarize(folder):
    result = json.loads((folder / "outcome.json").read_text())
    if (
        result["tracker"] != "DroneTracker"
        or result["delivery"] != "phone"
        or result["seed"] != int(folder.name.split("-")[1])
    ):
        raise ValueError("Wrong tracker, seed or delivery")
    data = trace(folder)
    if abs(data[-1]["time"] - result["time"]) > 1e-7:
        raise ValueError("Incomplete trace")
    flights = [t for t in data[:-1] if t["flight"] == "flying"]
    moving = [t for t in flights if size(t["rate"]) > 0.03]
    hover = len(flights) - len(moving)
    rejected = Counter(c for t in flights if (c := refusal(t)))
    preflight = Counter(
        c
        for t in data[:-1]
        if t["flight"] == "grounded"
        and t["time"] <= result.get("launch", math.inf)
        and (c := refusal(t))
    )
    states = Counter(map(activity, flights))
    fixes = [t for t in data if "allowance" in t]
    over = [t for t in fixes if t["error"] > t["allowance"]]
    if result["landed"] and result["truncated"]:
        raise ValueError("Touchdown after window")

    def extent(t):
        p = t["truth"]
        pad = data[0]["truth"]
        return math.hypot(p[0] - pad[0], p[2] - pad[2])

    def first(key):
        return next((t["time"] for t in flights if t[key]), None)

    def event(t):
        return {
            k: t[k]
            for k in (
                "i",
                "n",
                "time",
                "phase",
                "reason",
                "help",
                "goal",
                "battery",
                "budget",
                "noProgress",
                "waiting",
                "expired",
                "confidence",
                "pitch",
                "truth",
                "estimate",
                "bound",
                "visual",
                "controller",
                "paired",
                "half",
                "maxFree",
                "speedLimit",
                "causes",
            )
            if k in t
        }

    spans = []
    for key, g in groupby(flights, activity):
        chunk = list(g)
        spans.append(
            {
                "activity": key,
                "seconds": len(chunk) * DT,
                "start": event(chunk[0]),
                "end": event(chunk[-1]),
            }
        )
    dirs = [t for t in flights if "direction" in (refusal(t) or "")]
    attempts = [t for t in flights if size(t["wish"]) > 0 and abs(t["turn"]) <= 0.1]
    # Compare at picture ticks only, since these carry the corresponding paired rate.
    delta = [
        t
        for t in attempts
        if "paired" in t
        and "visual" in t
        and "controller" in t
        and not rejects(t["wish"], t["paired"])
        and not rejects(t["wish"], t["visual"])
        and rejects(t["wish"], t["controller"])
    ]
    change = [
        t
        for t in dirs
        if abs(t["turn"]) <= 0.1
        and t.get("slowHistory") is True
        and "visual" in t
        and "controller" in t
        and max(size(t["visual"]), size(t["controller"])) <= 0.5
    ]
    initial = next(
        (t["goal"] for t in flights if t.get("goal") and not t["returning"]), None
    )
    initial_ticks = [
        t
        for t in flights
        if initial and not t["returning"] and t.get("goal") == initial
    ]
    before_pad = [t for t in flights if not t["pad"]]
    tail = []
    for t in reversed([t for t in flights if not t["landing"]]):
        if t["reason"] not in ("stale", "silent"):
            break
        tail.append(t)
    return {
        "arm": folder.parent.name,
        "checked": len(change),
        "minTop": min(map(transition_top, change), default=None),
        "ceiling": sum(transition_top(t) >= 2.9 for t in change)
        if folder.name.startswith("home-")
        else None,
        "initial": initial,
        "initialSeconds": len(initial_ticks) * DT,
        "firstRadius": max(map(extent, initial_ticks), default=None),
        "goals": len(
            {tuple(t["goal"]) for t in flights if t.get("goal") and not t["returning"]}
        ),
        "padSeconds": sum(t["pad"] for t in flights) * DT,
        "padTurn": sum(t["pad"] and t["sticks"]["turn"] != 0 for t in flights) * DT,
        "prePad": dict(Counter(map(activity, before_pad))),
        "finalStale": len(tail) * DT,
        "finalNoFix": sum(not t["lock"] for t in tail) * DT,
        "finalCauses": dict(Counter(map(refusal, tail))),
        "site": folder.name,
        "seconds": result["time"] - 0.25,
        "distance": sum(math.dist(a["truth"], b["truth"]) for a, b in pairwise(data)),
        "flying": len(flights) * DT,
        "hover": hover * DT,
        "travel": max(map(extent, data)),
        "coarse": result["coarse"],
        "close": result["close"],
        "surface": result.get("surface"),
        "launch": result.get("launch"),
        "remaining": result["remaining"],
        "landed": result["landed"],
        "contact": result["contact"],
        "landing": result.get("landingError") if result["landed"] else None,
        "fixes": len(fixes),
        "over": len(over),
        "worst": max((t["error"] / t["allowance"] for t in fixes), default=None),
        "allGap": min((t["gap"] for t in data if size(t["rate"]) > 0.03), default=None),
        "lift": dict(
            Counter(c for t in data if t["flight"] == "takingOff" and (c := refusal(t)))
        ),
        "minGap": min((t["gap"] for t in moving), default=None),
        "minimum": data[-1].get("minimum"),
        "end": decision_end(data, result),
        "activities": dict(states),
        "refusals": dict(rejected),
        "preflight": dict(preflight),
        "returnAt": first("returning"),
        "padAt": first("pad"),
        "expiredAt": first("expired"),
        "landingAt": first("landing"),
        "crossed": sum(t["crossed"] for t in flights),
        "attempts": len(attempts),
        "directions": len(dirs),
        "latest": len(delta),
        "newVeto": sum("direction" in (refusal(t) or "") for t in delta),
        "slowDisabled": sum(t.get("slowHistory") is False for t in dirs),
        "turned": sum(abs(t["turn"]) > 0.1 for t in dirs),
        "lost": sum(not t["lock"] for t in flights),
        "longest": sorted(spans, key=lambda s: -s["seconds"])[:5],
        "landingEvent": next((event(t) for t in data if t["landing"]), None),
        "returnEvent": next((event(t) for t in flights if t["returning"]), None),
        "expiredEvent": next((event(t) for t in flights if t["expired"]), None),
        "outliers": [event(t) for t in over[:5]],
    }


def category(name):
    if name.startswith("refused · "):
        if "direction" in name or "transition" in name:
            return "Direction"
        return "Other refusal"
    if name.startswith("landing"):
        return "Landing"
    return {
        "settling": "Settling",
        "turn only": "Yaw only",
        "translation": "Translation",
        "pad inspection": "Pad",
    }.get(name, "Hold")


def number(value, scale=1, digits=2):
    return "—" if value is None else f"{value * scale:.{digits}f}"


def plot(results, out):
    colors = {
        "Translation": "#39CBB8",
        "Yaw only": "#4D90DE",
        "Settling": "#B5A1F8",
        "Pad": "#6AA6A1",
        "Hold": "#556A85",
        "Direction": "#FF9164",
        "Other refusal": "#F3CC6E",
        "Landing": "#9B6278",
    }
    by_site = defaultdict(list)
    for r in sorted(
        results,
        key=lambda r: (r["site"].split("-")[0] == "factory", r["site"], r["arm"]),
    ):
        by_site[r["site"]].append(r)
    canvas = Image.new("RGB", (1860, 342 + 210 * len(by_site)), "#0C1925")
    g = ImageDraw.Draw(canvas)

    def label(x, y, v, sz=24, color="#EDF3F7", anchor="lm"):
        g.text(
            (x, y),
            str(v),
            font=ImageFont.truetype(str(FONT), sz),
            anchor=anchor,
            fill=color,
        )

    label(60, 65, "Direction changes    /    Time in flight", 49)
    g.rounded_rectangle((1605, 34, 1794, 94), radius=30, fill="#173D40")
    label(1700, 64, "Simulated", 27, "#6FE1CB", "mm")
    label(
        60,
        128,
        "Real DroneTracker    ·    shared seed per group    ·    fraction of free flight",
        27,
        "#AAC2D1",
    )
    for j, (name, color) in enumerate(colors.items()):
        x = 60 + j * 220
        g.rounded_rectangle((x, 181, x + 23, 204), radius=5, fill=color)
        label(x + 34, 192, name, 23)
    for x, title in [(1400, "Flight s"), (1584, "Path m"), (1795, "Surface %")]:
        label(x, 258, title, 24, "#AAC2D1", "rm")
    label(64, 258, "Site", 24, "#AAC2D1")
    label(240, 258, "Pilot", 24, "#AAC2D1")
    label(472, 258, "0%", 22, "#AAC2D1")
    label(1280, 258, "100%", 22, "#AAC2D1", "rm")
    for j, (site, group) in enumerate(by_site.items()):
        top = 288 + j * 210
        g.line((60, top, 1796, top), fill="#294054", width=2)
        label(62, top + 40, site.title().replace("-", " "), 28)
        for i, r in enumerate(group):
            y = top + 37 + i * 46
            label(240, y, r["arm"].upper() + "    " + ARMS[r["arm"]], 23)
            x = 472
            states = Counter()
            for k, n in r["activities"].items():
                states[category(k)] += n
            if not states:
                label(x, y, r["end"], 22, "#AABECD")
            for name, color in colors.items():
                if not states[name]:
                    continue
                edge = x + 808 * states[name] / states.total()
                if round(edge) > round(x):
                    g.rectangle((round(x), y - 13, round(edge) - 1, y + 13), fill=color)
                x = edge
            for xx, v in [
                (1400, number(r["flying"], 1, 1)),
                (1584, number(r["distance"])),
                (1795, number(r["surface"], 100, 3)),
            ]:
                label(xx, y, v, 23, anchor="rm")
    canvas.save(out)


def counts(counter):
    return ", ".join(f"{key} {n}" for key, n in Counter(counter).most_common()) or "—"


def table(results):
    lines = [
        "| Flight | End | Flight s | Path m | Max radius m | Coarse % | Close % | Surface % | Hover s | Refusals | Contact | Landing cm | Over / locks | Worst × | Gap cm free / all |",
        "|---|---|" + "---:|" * 13,
    ]
    for r in results:
        arm, site = r["arm"], r["site"]
        vals = [
            f"[{site} {arm}](direction/{arm}/{site}/ticks.jsonl)",
            r["end"],
            number(r["flying"]),
            number(r["distance"]),
            number(r["travel"]),
            *(number(r[k], 100, 4) for k in ("coarse", "close", "surface")),
            number(r["hover"]),
            sum(r["refusals"].values()),
            "yes" if r["contact"] else "no",
            number(r["landing"], 100),
            f"{r['over']} / {r['fixes']}",
            number(r["worst"], 1, 3),
            number(r["minGap"], 100) + " / " + number(r["allGap"], 100, 3),
        ]
        lines.append("| " + " | ".join(map(str, vals)) + " |")
    return lines


def aggregate(results):
    lines = [
        "| Arm · home | Launched | Total path m | Mean coarse % | Mean close % | Mean surface % | Flight s | Hover s | Direction s | Other refusals s | Transitions | Over / locks | Contacts | Landed |",
        "|---|" + "---:|" * 13,
    ]
    for a, name in ARMS.items():
        group = [r for r in results if r["arm"] == a and r["site"].startswith("home-")]
        flown = [r for r in group if r["launch"] is not None]

        def total(key, group=group):
            return sum(r[key] for r in group)

        direction = sum(
            n
            for r in group
            for k, n in r["refusals"].items()
            if category("refused · " + k) == "Direction"
        )
        other = sum(sum(r["refusals"].values()) for r in group) - direction
        values = [
            a + " · " + name,
            f"{len(flown)} / {len(group)}",
            number(total("distance")),
            *(
                number(sum(r[k] for r in flown) / len(flown) if flown else None, 100, 4)
                for k in ("coarse", "close", "surface")
            ),
            number(total("flying")),
            number(total("hover")),
            number(direction * DT),
            number(other * DT),
            total("crossed"),
            f"{total('over')} / {total('fixes')}",
            total("contact"),
            total("landed"),
        ]
        lines.append("| " + " | ".join(map(str, values)) + " |")
    return lines


def breakdown(results):
    lines = [
        "| Flight | Guard refusals in flight · ticks | Preflight · ticks | Automatic ascent · ticks | 50 ms direction vetoes | Mismatch only with newer FC · pictures | Passed change · ticks |",
        "|---|---|---|---|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r['site']} {r['arm']} | {counts(r['refusals'])} | {counts(r['preflight'])} | {counts(r['lift'])} | {r['directions']} | {r['newVeto']} / {r['latest']} | {r['crossed']} |"
        )
    return lines


def brake(results):
    paired = [r for r in results if r["arm"] == "d"]
    lines = [
        "| Both | First return s | First settling timeout s | First pad inspection s | First landing request s | Remaining % | Longest uninterrupted state |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in paired:
        longest = r["longest"]
        summary = "—"
        if longest:
            s = longest[0]
            summary = f"{s['activity']} · {s['seconds']:.2f} s from {s['start']['time']:.2f} s"
        lines.append(
            "| "
            + " | ".join(
                [
                    r["site"],
                    *(
                        number(r[k])
                        for k in (
                            "returnAt",
                            "expiredAt",
                            "padAt",
                            "landingAt",
                            "remaining",
                        )
                    ),
                    summary,
                ]
            )
            + " |"
        )
    states = Counter()
    for r in paired:
        states.update(r["activities"])
    lines.extend(
        [
            "",
            "| Both · seconds | "
            + " | ".join(r["site"] for r in paired)
            + " | Total s |",
            "|---|" + "---:|" * (len(paired) + 1),
        ]
    )
    for key, n in states.most_common():
        lines.append(
            "| "
            + key
            + " | "
            + " | ".join(f"{r['activities'].get(key, 0) * DT:.2f}" for r in paired)
            + f" | {n * DT:.2f} |"
        )
    return lines


def rule(results):
    lines = [
        "| Guard swap | First differing sticks or action · tick | Old → new | Direction vetoes | Turn | Prior speed blocks | Slow candidates | Need ≥2.90 m | Min top m | Velocity conflicts | Crossed |",
        "|---|---:|---|" + "---:|" * 8,
    ]
    for r in results:
        if r["arm"] not in "cd":
            continue
        x = r["diverge"]
        event = "—" if not x else x.get("before", "—") + " → " + x["after"]
        vals = [
            r["site"] + " " + r["arm"],
            x["i"] if x else "identical",
            event,
            r["directions"],
            r["turned"],
            r["slowDisabled"],
            r["checked"],
            r["ceiling"] if r["ceiling"] is not None else "—",
            number(r["minTop"], 1, 3),
            r["refusals"].get("velocityConflict", 0),
            r["crossed"],
        ]
        lines.append("| " + " | ".join(map(str, vals)) + " |")
    return lines


def timing(results):
    lines = [
        "| Both | Survey goals | First goal s | First goal radius m | Pad mode s | Pad yaw s | Final stale / silent s | Of which no fix s | Final landing help |",
        "|---|" + "---:|" * 7 + "---|",
    ]
    for r in results:
        if r["arm"] != "d":
            continue
        vals = [
            r["site"],
            r["goals"],
            *(
                number(r[k])
                for k in (
                    "initialSeconds",
                    "firstRadius",
                    "padSeconds",
                    "padTurn",
                    "finalStale",
                    "finalNoFix",
                )
            ),
            (r["landingEvent"] or {}).get("help", "—"),
        ]
        lines.append("| " + " | ".join(map(str, vals)) + " |")
    return lines


def replay(data, probe):
    """Stop on any change to the recorded flight. Ignore only the new observations."""
    extra = {"visited", "routeCount", "arc", "regroup", "shaft", "search"}
    if len(probe) > len(data):
        raise ValueError("Probe exceeds original flight")
    for old, new in zip(data, probe, strict=False):
        if {k: v for k, v in new.items() if k not in extra} != {
            k: v for k, v in old.items() if k not in extra
        }:
            raise ValueError(f"Replay diverged at tick {new['i']}")
    return probe


def evidence(root, completed):
    search = []
    shafts = []
    for path in completed:
        if path.parent.name != "d":
            continue
        data = trace(path)
        probe = root / "probe" / path.name
        if (probe / "outcome.json").exists():
            stop = json.loads((probe / "outcome.json").read_text())
            prefix = trace(probe)
            if stop["truncated"]:
                # Exclude the drain through the last delayed picture.
                prefix = prefix[: (prefix[-1]["i"] // 20) * 20]
            data = replay(data, prefix)
        for t in data:
            if "search" in t:
                for mode, a in zip(["cruise", "slow"], t["search"], strict=True):
                    fields = [
                        path.name,
                        t["i"],
                        mode,
                        t.get("visited"),
                        number(a["half"][0], 100),
                        a["fits"],
                        a["reachable"],
                        a["precise"],
                        number(a.get("minimum"), 100),
                        number(a["capture"], 100),
                        number(a["rangeError"], 100),
                    ]
                    search.append("| " + " | ".join(map(str, fields)) + " |")
        checks = [t for t in data if "shaft" in t]
        if not checks:
            continue
        q = [t["shaft"] for t in checks]

        def total(k, q=q):
            return sum(item[k] for item in q)

        best = max(q, key=lambda x: x["ready"] / x["columns"])
        fields = [
            path.name,
            f"{checks[0]['i']}–{checks[-1]['i']}",
            len(q),
            total("updated"),
            total("fits"),
            total("plane"),
            sum(item["result"] == "clear" for item in q),
            f"{best['ready']} / {best['columns']}",
            *(
                number(total(k) / total("columns"), 100, 1)
                for k in ["missing", "sparse", "uncertain", "old", "ready"]
            ),
        ]
        shafts.append("| " + " | ".join(map(str, fields)) + " |")
    if not search and not shafts:
        return []
    return [
        "## Both changes · station and pad observations",
        "",
        "Read-only probes on arm d. Where a separate [replay](direction/probe/) exists, every original field on every tick of the prefix must match before scoring. A truncated probe excludes the drain. These are samples of the flights above, never additional batteries.",
        "",
        "| Site | Return tick | Search | Visited | Half width cm | Fits here | Nodes | Precise | Best uncertainty cm | Map capture cm | Map range % |",
        "|---|---:|---|---:|---:|---|---:|---:|---:|---:|---:|",
        *search,
        "",
        "At entry to a local return, rebuild both station lattices using G’s actual Routes on a snapshot. Precise counts nodes satisfying 5 × height × map range error + map capture bound ≤32 cm, a necessary test before ranking (Planner.swift). Zero nodes can explain a failed search. A nonzero count alone proves neither a usable view nor the reason for a return.",
        "",
        "| Site | Tick range | Checks | Map updated | Fits | Plane | Shaft clear | Best ready | Missing % | Sparse % | Error % | Old % | Ready % |",
        "|---|---|" + "---:|" * 11,
        *shafts,
        "",
        "At locked camera pictures during pad inspection, repeat Explorer.inspectPad’s stationary footprint and call the actual Volume.landingShaft. Fits and plane are separate prerequisites. The final five columns partition all requested 16 cm columns by first failed support condition in Support.swift. Missing includes spin-only. Sparse means fewer than two hits, error exceeds 5 cm, old exceeds 0.4 s since observation in map time. Ready still needs terrain, intervening air, slope, boundary and a fresh plane. Best ready is the most complete single footprint.",
        "",
    ]


def report(root, finished_only=False):
    refs = json.loads((root / "refs.json").read_text())
    results = []
    completed = []
    for folder in cases(root):
        if finished_only and not (folder / "exit").exists():
            continue
        completed.append(folder)
        if (folder / "exit").read_text() != "0":
            raise ValueError(f"Worker failed {folder}")
        r = summarize(folder)
        if r["arm"] in "ab" and r["crossed"]:
            raise ValueError("Original guard crossed a measured cone")
        if r["arm"] in "cd":
            other = "a" if r["arm"] == "c" else "b"
            if not (root / other / folder.name / "exit").exists():
                raise ValueError("Incomplete guard pair")
            r["diverge"] = compare_guards(
                trace(root / other / folder.name), trace(folder)
            )
        results.append(r)
    results.sort(key=lambda r: (r["site"].startswith("factory"), r["site"], r["arm"]))
    (root / "summary.json").write_text(json.dumps(position_notice.records(results), indent=2, allow_nan=False))
    if not results:
        raise ValueError("No completed flights")
    sites = Counter(r["site"] for r in results)
    paired = [r for r in results if sites[r["site"]] == 4]
    plot(results, root.parent / "direction.png")
    parts = [
        "# Simulated · Direction changes",
        "",
        "Real DroneTracker, guarded closed-loop flight. Previous ScanSim coverage used a stand-in tracker. Every flight score here uses the real tracker. One battery per launch. Camera effects on. No changes to thresholds, controller, tracker or explorer within a revision.",
        "",
        f"Harness {refs['F']}. C {refs['C']}. Original A and G from {refs['OLD']}. Transition A {refs['A']}. Settling G {refs['G']}. The G change includes the two-picture settling rule, speed shaping, bent directions, crossing speed and a timeout. This experiment identifies the effect of that revision as a whole.",
        "",
        "![Simulated · time in flight](direction.png)",
        "",
        "## Paired homes",
        "",
        *aggregate(paired),
        "",
        "Totals across complete four-arm groups, same Home 1 layout with seeded dimensions and optical, radio and motion disturbances. Coverage means include launched flights only. A paired guard effect compares c with a or d with b. An explorer effect compares b with a or d with c. A new route can change every later observation.",
        "",
        "## One battery per flight",
        "",
        *table(results),
        "",
        "Each link opens the 20 Hz JSON lines. True 3D path includes take-off and landing. Radius is horizontal distance from the pad. Free flight excludes automatic ascent and descent. Hover means true speed ≤3 cm/s, including yaw. Gap uses exact simulator box-to-surface clearance sampled every 50 ms above that speed in free flight and then across all phases including the floor at lift-off and touchdown. Contact uses continuous simulator collision checks. Landing error is Euclidean pad distance at touchdown. Over / locks counts delivered usable positions whose true exposure error exceeds the reported capture bound. A dash means no measurement.",
        "",
        "Both independent scorers use actual simulated camera geometry at 4 Hz. Coarse and close are two-angle footprint fractions at 1 cm and 2.5 mm per pixel. Surface is reachable area seen at 0.35–5 m with at least 15° separation. The scorers use truth only after the pilot receives its own estimated pose. Wires remain collision hazards, outside the area denominator. The 750 s limit exceeds the 720 s model battery. Launch attempts stop after 10 s without a take-off. The factory uses the pad at (2, −5) m and only proceeds if the guard launches.",
        "",
        "## Refusals",
        "",
        *breakdown(results),
        "",
        "Both reserve and no return budget are FlightGuard battery decisions. With no finite cost from the explorer the guard uses infinity for the return budget (FlightGuard.swift, cb98ff9ed lines 399–405). This can end a flight even at high charge. Unverified records landingSiteUnverified at the first decision. One tick is 50 ms. Ascent decisions are listed separately because the aircraft is executing its automatic climb. Each non-landing refusal has one primary observed cause. The transition guard checks braking before the direction proof. A direction veto identifies the failing measured cone, including cases where the transition cannot be proved. Transition map means the final 1 mm transition query reached the map and failed. Missing positions count separately. Landing holds are in the time budget. Mismatch is vetoes / picture ticks where visual and paired FC vectors both permit a translation but the newer controller vector disagrees. Passed change counts translated ticks outside at least one original direction cone.",
        "",
        "## Did the guard permit a new direction?",
        "",
        *rule(results),
        "",
        "Compare c with a and d with b. Identical refers to every stick and flight action through the drain, excluding gimbal. Prior speed and turn filters may overlap. Slow candidates have a primary angular veto, turn ≤0.1 rad/s, slow history, both velocities present and measured speeds ≤0.5 m/s. These are necessary conditions. The actual command may also exceed 0.5 m/s.",
        "",
        "For the frozen transition only, compute a lower bound for the top of its box from Transition.swift. With e = decision time − pose stamp + 0.085, u = 3 max(0.01, velocity sigma) + 0.03 and p = e + 0.70, top ≥ estimated y + 0.14 + capture bound + u e + 0.60 p + 0.20 + (0.45 + u)(p + 2/3). Omit any extra FC age and height discrepancy. The proof needs strictly more headroom than this. Home 1 ceilings are at most 2.90 m (World.swift, 6e6f82271). This independent necessary test applies even with perfect map coverage.",
        "",
        "## Both changes · time budget",
        "",
        *brake(results),
        "",
        *timing(results),
        "",
        "Goals count distinct non-return goal positions. First goal time includes lateral crossings and holds while that station remains selected. Pad mode covers every tick with the inspection flag, including refusals. Pad yaw counts nonzero turn sticks there. Final stale / silent measures the contiguous stale or silent decisions immediately before landing, including short recoveries still waiting for confirmation. The guard can initiate descent after two seconds of unresolved unsafe tracking (FlightGuard.swift). No fix is the part without a usable lock.",
        "",
        "The rows partition free flight by the first applicable state. Landing and a refusal take precedence over translation. Then come pad inspection, reacquisition, a hover with an active settling timer, yaw and other holds. Translation is an accepted stick command. Hover in the flight table is measured speed and can overlap any state. All event times are on the virtual clock starting at 0.25 s.",
        "",
        *evidence(root, completed),
        "[First events, longest spells, bounds and all counts](direction/summary.json). Tick i and exposure n are zero-based. Ticks without a newly evaluated exposure omit n. Position and velocity vectors use metres and seconds with positive Y up. A paused worker stays blocked between ticks with all actors, codec and random streams retained. No clock time from the shared runner enters the flight.",
    ]
    finding = root / "findings.md"
    if finding.exists():
        parts[2:2] = [finding.read_text().strip(), ""]
    (root.parent / "direction.md").write_text(position_notice.markdown("\n".join(parts)) + "\n")


if __name__ == "__main__":
    report(Path(sys.argv[1]), sys.argv[2:] == ["--finished-only"])
