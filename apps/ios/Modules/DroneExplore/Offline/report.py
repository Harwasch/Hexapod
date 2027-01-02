"""Reduce paired room flights. All times are simulator seconds."""

import csv
import itertools
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

from holds import measure
from seconds import classify


def save(file, rows):
    if not rows:
        return
    with file.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def events(ticks, before):
    """Keep masked conditions open until the corresponding gate runs again."""
    pending = {}
    lock = {"confidence", "limits", "camera", "fix"}
    gaps = {"route", "current", "pad"}

    for t in ticks:
        now = t["time"]
        if t["flight"] != "flying":
            continue
        reason = t.get("searchReason")
        if before:
            reason = {
                "recover bearing": "landmarks",
                "pad proof": "pad",
                "awaiting fix": "fix",
                "reorder": "unavailable",
                "depth bound": "unavailable",
            }.get(reason)
        if reason not in (
            "confidence",
            "limits",
            "landmarks",
            "fix",
            "camera",
            "route",
            "current",
            "pad",
            "unavailable",
            "retrace",
        ):
            reason = None
        if (
            reason == "fix"
            and t["lock"]
            and t["confidence"] >= 0.75
            and "confidence" in pending
        ):
            reason = "confidence"  # include the strong-picture confirmation period
        terminal = t.get("returnReason") or (
            f"guard {t['reason']}" if t["action"] in ("land", "forceLand") else None
        )
        if terminal:
            if terminal == "approach":
                terminal = "confidence" if t["confidence"] < 0.75 else "limits/camera"
            terminal = {
                "pad proof": "pad",
                "landmark recovery": "landmarks",
                "no admitted leg": "unavailable",
            }.get(terminal, terminal)
            pending.setdefault(terminal, now)
            for cause, start in pending.items():
                yield cause, start, now, "return"
            return
        if reason:
            pending.setdefault(reason, now)
        for cause in list(pending):
            if (
                reason is None
                or (cause in lock and reason not in lock)
                or (cause in gaps and reason in {"landmarks", "unavailable", "retrace"})
            ):
                yield cause, pending.pop(cause), now, "cured"
    for cause, start in pending.items():
        yield cause, start, ticks[-1]["time"], "open"


def reduce_flight(path, rows, cells, ledger, episodes, holds):
    ticks = list(map(json.loads, (path / "ticks.jsonl").read_text().splitlines()))
    outcome = json.loads((path / "outcome.json").read_text())
    version, arm, name = path.parts[-3:]
    identity = {"arm": arm, "home": name.split("-")[-1], "version": version}
    holds.extend(measure(path, ticks, identity))
    for cause, start, end, result in events(ticks, version.startswith("before")):
        episodes.append(
            dict(
                **identity,
                cause=cause,
                start=round(start, 2),
                end=round(end, 2),
                duration=round(end - start, 2),
                result=result,
            )
        )
    loss = None
    for t in ticks:
        if t["reason"] == "noWayHome":
            loss = t["time"] if loss is None else loss
        if (
            loss is not None
            and (t.get("budget") is not None or t is ticks[-1])
            and (t["reason"] != "noWayHome" or t is ticks[-1])
        ):
            episodes.append(
                dict(
                    **identity,
                    cause="guard noWayHome",
                    start=round(loss, 2),
                    end=round(t["time"], 2),
                    duration=round(t["time"] - loss, 2),
                    result="cured"
                    if t.get("budget") is not None and t["reason"] != "noWayHome"
                    else "open",
                )
            )
            loss = None
    total, elapsed = Counter(), Counter()
    metres = turns = sweep = yaw_rest = yaw_move = 0
    for a, b in itertools.pairwise(ticks):
        assert b["i"] == a["i"] + 1 and abs(b["time"] - a["time"] - 0.05) < 1e-6
        group, cause = classify(a)
        total[group] += 1
        if group == "refused" and a["causes"]:
            cause += " / " + str(a["causes"][0])
        elapsed[group, cause] += 1
        if a["flight"] == "flying":
            metres += math.dist(a["truth"], b["truth"])
            turns += a.get("searchReason") == "bearing" and group == "hover"
            sweep += a.get("searchReason") == "wall sweep" and group == "hover"
            if "trueYaw" in a and "trueYaw" in b:
                dyaw = abs(math.remainder(b["trueYaw"] - a["trueYaw"], 2 * math.pi))
                if dyaw > 0.05 * 0.05:
                    if math.hypot(*a["rate"]) > 0.05:
                        yaw_move += 1
                    else:
                        yaw_rest += 1
    for (category, why), count in sorted(elapsed.items()):
        ledger.append(dict(**identity, category=category, why=why, seconds=count / 20))
    votes = {}
    blocked = {}
    sharp = raw = None
    passes = []
    pictures = Counter()
    for line in (path / "worker.log").open():
        if not line.startswith("ROOM_"):
            continue
        code, *v = line.split()
        if code == "ROOM_SHARP":
            sharp = v
        if code == "ROOM_SCORE":
            raw = v
        if code == "ROOM_PICTURE":
            pictures[v[1]] += 1
        if code == "ROOM_END":
            passes.append(
                (
                    round(float(v[0]), 2),
                    *(
                        round(float(x) * 100, 2)
                        for x in [raw[1], raw[2], sharp[4], sharp[5]]
                    ),
                )
            )
        if code not in ("ROOM_VOTE", "ROOM_CELL", "ROOM_CLEAR", "ROOM_RAY"):
            continue
        key = tuple(v[1:4])
        if code == "ROOM_VOTE":
            votes[key] = (v[4], v[5], v[0], v[6], v[7])
        if code == "ROOM_CELL":
            kind = v[13]
            slot = (kind, key)
            origin, prior, at, bound, error = votes.get(
                key, ("initial", "", "", "", "")
            )
            if v[4] == "unknown":
                origin = "unknown"
            if v[4] == "excluded":
                origin = "excluded"
            item = dict(
                **identity,
                scope=kind,
                cell=" ".join(key),
                first=round(float(v[0]), 2),
                status=v[5],
                state=v[4],
                source=origin,
                prior=prior,
                vote=at,
                bound=bound,
                relativeError=error,
                box=" ".join(v[6:8]),
                from_m=" ".join(v[8:11]),
                yaw=round(math.degrees(float(v[11])), 1),
                pitch=round(math.degrees(float(v[12])), 1),
                rays=0,
                end="",
                resolution="open",
            )
            if slot in blocked:
                blocked[slot].update(end=item["first"], resolution="changed")
            cells.append(item)
            blocked[slot] = item
        if code == "ROOM_RAY":
            for kind in ("active", "quote", "station"):
                if (kind, key) in blocked:
                    blocked[kind, key]["rays"] += 1
        if code == "ROOM_CLEAR" and (v[5], key) in blocked:
            blocked.pop((v[5], key)).update(end=round(float(v[0]), 2), resolution=v[4])
    assert raw and sharp and raw[0] == sharp[0]
    assert math.isclose(float(raw[1]), outcome["surface"], abs_tol=1e-6)
    rows.append(
        dict(
            **identity,
            raw3D=round(float(raw[1]) * 100, 2),
            sharp3D=round(float(sharp[4]) * 100, 2),
            rawClose=round(float(raw[2]) * 100, 2),
            sharpClose=round(float(sharp[5]) * 100, 2),
            blur=round(int(sharp[2]) / int(sharp[1]) * 100, 2),
            frames=sharp[1],
            metres=round(metres, 2),
            moving=total["moving"] / 20,
            bearing=turns / 20,
            wallSweep=sweep / 20,
            yawRest=yaw_rest / 20 if "trueYaw" in ticks[0] else "",
            yawMoving=yaw_move / 20 if "trueYaw" in ticks[0] else "",
            hover=total["hover"] / 20,
            refused=total["refused"] / 20,
            aircraft=total["aircraft"] / 20,
            contacts=int(outcome["contact"]),
            landed=outcome["landed"],
            pictures=dict(pictures),
            passes=passes,
        )
    )


def blockers(cells, episodes):
    """Condense re-entry churn. Keep first target angles and count actual clears."""
    # Station diagnostics while in motion can be wider than the actual
    # retained box. Keep only old station failures that overlap a pad hold.
    pad = defaultdict(list)
    for e in episodes:
        if e["cause"] == "pad":
            pad[e["arm"], e["home"], e["version"]].append((e["start"], e["end"]))
    summary = {}
    for v in cells:
        if v["arm"] not in ("map,pose", "real") or v["version"] not in (
            "after",
            "baseline",
            "before",
        ):
            continue
        if v["scope"] == "station" and (
            v["version"] != "before"
            or not any(
                v["first"] <= end and (v["end"] == "" or v["end"] > start)
                for start, end in pad[v["arm"], v["home"], v["version"]]
            )
        ):
            continue
        key = tuple(v[k] for k in ("arm", "home", "version", "scope", "cell", "source"))
        if key not in summary:
            row = v.copy()
            for field in ("vote", "bound", "relativeError"):
                if row[field] != "":
                    row[field] = round(float(row[field]), 4)
            for field in ("box", "from_m"):
                row[field] = " ".join(f"{float(c):.3f}" for c in row[field].split())
            for field in ("end", "resolution"):
                del row[field]
            row.update(rays=0, entries=0, free=0, outside=0, last="", last_s="")
            summary[key] = row
        row = summary[key]
        row["rays"] += v["rays"]
        row["entries"] += 1
        row["free"] += int(v["resolution"] == "free")
        row["outside"] += int(v["resolution"] == "outside")
        row["last"] = v["resolution"]
        row["last_s"] = v["end"]
    return list(summary.values())


def main(root):
    rows, cells, ledger, episodes = [], [], [], []
    holds = []
    for outcome in sorted(root.glob("*/*/homes-*/outcome.json")):
        reduce_flight(outcome.parent, rows, cells, ledger, episodes, holds)
    save(root / "holds.csv", holds)
    save(root / "scores.csv", rows)
    save(root / "cells.csv", cells)
    save(root / "blockers.csv", blockers(cells, episodes))
    save(root / "seconds.csv", ledger)
    save(root / "episodes.csv", episodes)
    counts = defaultdict(list)
    for episode in episodes:
        counts[
            episode["arm"], episode["home"], episode["version"], episode["cause"]
        ].append(episode)
    summary = []
    for (arm, home, version, cause), group in sorted(counts.items()):
        cures = [v["duration"] for v in group if v["result"] == "cured"]
        summary.append(
            {
                "arm": arm,
                "home": home,
                "version": version,
                "condition": cause,
                "fired": len(group),
                "cured": len(cures),
                "seconds": " ".join(map(str, cures)),
                "other": " ".join(v["result"] for v in group if v["result"] != "cured"),
            }
        )
    save(root / "conditions.csv", summary)
    groups = defaultdict(list)
    for item in cells:
        groups[item["version"], item["arm"], item["home"], item["scope"]].append(item)
    for name, group in groups.items():
        print(
            name,
            len({v["cell"] for v in group}),
            Counter(v["source"] for v in group),
            Counter(v["resolution"] for v in group),
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
