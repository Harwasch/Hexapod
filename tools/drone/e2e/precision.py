"""Exposure-based metrics shared between the guarded and survey reports."""

import math
from statistics import median


def distribution(values):
    if not values:
        return "—"
    values = sorted(values)
    return f"{median(values):.3f} / {values[math.ceil(0.95 * len(values)) - 1]:.3f}"


def fraction(n, count):
    return f"{n}/{count} ({n / count:.1%})" if count else "—"


def precision(rows, home=False, *, contact=False):
    gap = longest = locks = tight = flying = save = narrow = 0
    bounds, errors = [], []
    for i, r in enumerate(rows):
        if i != r["n"]:
            raise ValueError("Missing or reordered picture")
        if r["cruise"]:
            flying += 1
            # A body can cover the camera during a recorded strike. Count
            # that exposure as untight, and retain the safety failure.
            if not (0 < r["clearance"] < math.inf or (contact and r["clearance"] == 0)):
                raise ValueError("No positive clearance in flight")
        if not r["lock"]:
            gap += 1
            longest = max(longest, gap)
            continue
        gap = 0
        b = r["bound"]
        if not (0 < b < math.inf and 0 <= r["error"] < math.inf):
            raise ValueError("Invalid estimate")
        locks += 1
        save += b < 0.30 and r["camera"]
        narrow += b < 0.30
        if r["moving"]:
            bounds.append(b)
            errors.append(r["error"])
        if r["cruise"]:
            limit = min(0.30 if home else math.inf, r["clearance"] * 0.2)
            tight += b < limit
            r["tight"] = b < limit
    return {
        "availability": locks / max(1, len(rows)),
        "useful": tight / max(1, flying),
        "values": [
            fraction(tight, flying),
            distribution(bounds),
            distribution(errors),
            f"{longest / 10:.1f}",
            fraction(narrow, locks),
            fraction(save, locks),
            fraction(sum(b < 0.30 for b in bounds), len(bounds)),
        ],
    }


HEADER = "Tight / cruise | Moving bound m | Moving error m | Gap s | <30 cm / locks | Camera <30 cm / locks | Moving <30 cm / moving locks"
NOTE = (
    "Moving columns use horizontal speed above 0.10 m/s, median / nearest-rank p95. "
    "Gap counts consecutive missing positions at 10 Hz, including dropped pictures. "
    "Save precision requires a camera pose and stated bound strictly below 30 cm at exposure. "
    "Tight means a usable lock below 20% of true centre-to-surface clearance "
    "(1 m at 5 m in open air), capped at 30 cm in homes. "
    "Require 90% locked overall, 90% tight in cruise and zero bound misses. "
    "A 25 m bound cannot demonstrate useful localization."
)


def recovery(data, rows):
    """Ground patch recurrence is truth for scoring, never tracker input."""
    first = {}
    visits = supported = contractions = 0
    previous = None
    loops = 0
    needs_recovery = False
    for t, r in zip(data, rows, strict=True):
        observed = t.get("loops", 0)
        closure = observed > loops
        loops = observed
        if r["cruise"] and r["lock"] and not r["tight"]:
            needs_recovery = True
        patch = t.get("ground")
        if patch is not None and r["cruise"] and t["delivered"]:
            x, _, z = patch
            key = (math.floor(x), math.floor(z))
            n, distance = first.setdefault(key, (r["n"], r["distance"]))
            if r["n"] - n >= 200 and r["distance"] - distance >= 20:
                visits += 1
                if r.get("tight") and r["camera"] and (closure or t["anchored"]):
                    supported += 1
                    if previous is not None and r["bound"] < previous:
                        contractions += 1
                        needs_recovery = False
        if r["lock"]:
            previous = r["bound"]
    return (
        f"{contractions} / {supported} / {visits}",
        supported > 0 and not needs_recovery,
    )
