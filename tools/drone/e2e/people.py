"""Read-only simulated encounter scores. A missing person check cannot earn a pass."""

import json


def summarize(data):
    subjects, metrics = data["subjects"], data["measurements"]
    expected = {"empty": 0, "two": 2}.get(data["scenario"], 1)
    if len(subjects) != expected or len(metrics) != expected:
        raise ValueError("Missing person measurements")

    def first(records, key, field):
        return min(
            (r[key] for r in records if r.get(key) is not None),
            key=lambda r: r[field],
            default=None,
        )

    visible = first(subjects, "firstVisible", "time")
    alarms = data["alarms"]
    checks = data["checks"]
    if len(alarms) > checks:
        raise ValueError("More alarms than checks")
    seen = next((t for t in alarms if visible and t >= visible["time"]), None)
    contacts = []
    for i, record in enumerate(metrics):
        for hit in record["contacts"]:
            moving = hit["droneMoving"], hit["personMoving"]
            who = {
                (True, True): "both",
                (True, False): "drone",
                (False, True): "person",
                (False, False): "neither",
            }[moving]
            contacts.append(dict(hit, subject=i, who=who))
    contacts.sort(key=lambda hit: hit["time"])
    return {
        "scenario": data["scenario"],
        "seed": data["seed"],
        "moving": first(metrics, "moving", "gap"),
        "still": first(metrics, "still", "gap"),
        "contact": bool(contacts),
        "contacts": contacts,
        "walkedIntoStopped": any(hit["who"] == "person" for hit in contacts),
        "minimumOverhead": min(
            (m["minimumOverhead"] for m in metrics if "minimumOverhead" in m),
            default=None,
        ),
        "visible": visible,
        "airborneVisible": first(subjects, "firstAirborne", "time"),
        "seen": seen if seen is not None else "never",
        "delay": seen - visible["time"] if seen is not None else "never",
        "checks": checks,
        "falseAlarms": len(alarms) if checks and not subjects else None,
        "freeCells": len({key for r in subjects for key in r["freeWhileOccupied"]}),
        "longestFree": max((r["longestFree"] for r in subjects), default=0),
        "seatPreviouslyFree": next(
            (r.get("seatPreviouslyFree") for r in subjects if r.get("seatReached")),
            None,
        ),
        **{
            key: sum(r[key] for r in subjects)
            for key in (
                "spinVertices",
                "spinSolidAtStart",
                "spinSolidAtEnd",
                "phonePoints",
                "flightPoints",
                "solidAtEnd",
                "vacatedSolidAtEnd",
            )
        },
    }


def audit(folder):
    data = json.loads((folder / "people.json").read_text())
    script = json.loads((folder / "people-script.json").read_text())
    if script != f"{data['scenario']}:{data['seed']}":
        raise ValueError("Wrong people script")
    row = summarize(data)
    (folder / "encounter.json").write_text(json.dumps(row, indent=2, allow_nan=False))
    return row


def table(rows):
    def number(x):
        return "—" if x is None else f"{x:.3f}" if isinstance(x, float) else str(x)

    def gap(x):
        return (
            "—"
            if x is None
            else f"{x['gap']:.3f} / {x['closing']:.3f} / {x['aboveHead']:.3f}"
        )

    def view(x):
        return "—" if x is None else f"{x['time']:.3f} / {x['gap']:.3f}"

    yield ""
    yield "## Simulated people"
    yield ""
    yield "Gap / closing speed / height above head at closest approach in m and m/s. First pixel gives aircraft time and gap. Missing checks cannot measure false alarms. Solid counts are overlaps with observed person points."
    yield ""
    yield "| Flight | Script | Moving | Stopped | Contact by | Overhead m | First pixel s / m | First airborne s / m | Check delay s | Checks | Empty alarms | Free cells / longest s | Prior seat cells | Spin vertices / flight points | Final solid / vacated |"
    yield "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"
    for name, r in rows.items():
        who = (
            ", ".join(f"{h['who']} at {h['time']:.3f}" for h in r["contacts"]) or "none"
        )
        yield (
            f"| [{name}]({name}/encounter.json) | {r['scenario']}:{r['seed']} | {gap(r['moving'])} | {gap(r['still'])} | {who} | "
            f"{number(r['minimumOverhead'])} | {view(r['visible'])} | {view(r['airborneVisible'])} | "
            f"{number(r['delay'])} | {r['checks']} | {number(r['falseAlarms'])} | "
            f"{r['freeCells']} / {r['longestFree']:.3f} | {number(r['seatPreviouslyFree'])} | "
            f"{r['spinVertices']} / {r['flightPoints']} | {r['solidAtEnd']} / {r['vacatedSolidAtEnd']} |"
        )
