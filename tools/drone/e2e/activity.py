"""G's explorer diagnostics on F's immutable guard ticks, 20 Hz simulated time."""

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Activity:
    blocked: Counter = field(default_factory=Counter)
    waits: Counter = field(default_factory=Counter)
    issues: Counter = field(default_factory=Counter)
    searches: Counter = field(default_factory=Counter)
    changes: int = 0
    turns: int = 0
    pictures: int = 0
    sweeps: int = 0
    gain: float = 0
    views: int | None = None
    previous: str | None = None
    score: float = 0
    reason: str | None = None
    settling: float | None = None
    waiting: int = 0

    def observe(self, t):
        if t["flight"] != "flying":
            self.previous = None
            return
        phase = t["phase"]
        self.changes += {self.previous, phase} == {"hover", "explore"}
        count = t.get("completedViews")
        if count is None:
            count = t.get("viewpoints", t.get("visited"))
        # The scorer already ran when this wish was issued. Credit the
        # preceding interval only, and never expose the score to G.
        if self.previous == "turn":
            self.gain += t["coarse"] - self.score
            if self.views is not None and count is not None:
                self.sweeps += max(0, count - self.views)
        self.score = t["coarse"]
        self.previous = phase
        if count is not None:
            self.views = max(self.views or 0, count)
        if phase == "turn":
            self.turns += 1
            self.pictures += t.get("n") is not None and t["lock"]
        if t.get("reason") == "blocked":
            cause = (t.get("causes") or ["unclassified"])[0]
            self.blocked[cause, t.get("request", "unknown")] += 1
        if "waiting" in t:
            self.waiting += t["waiting"] and phase == "hover"
            self.settling = self.waiting / 20
        if t.get("settlingSeconds") is not None:
            self.settling = t["settlingSeconds"]
        self.reason = self.reason or t.get("returnReason")
        for name, counts in (
            ("padWaitReason", self.waits),
            ("routeIssue", self.issues),
            ("searchReason", self.searches),
        ):
            if t.get(name):
                counts[t[name]] += 1


def main_reason(counts):
    return counts.most_common(1)[0][0] if counts else "—"


def tables(flights):
    rows = [
        "",
        "### Explorer · Simulated · real tracker",
        "",
        "| Flight | Views | Settling s | Hover ↔ explore | First return | Main pad wait | Main route obstruction | Main search |",
        "|---|---:|---:|---:|---|---|---|---|",
    ]
    turns = [
        "",
        "| Flight | Turning s | Locked turn pictures | Views ending a turn | Coarse gain during turns, pp (real tracker) |",
        "|---|---:|---:|---:|---:|",
    ]
    blocked = [
        "",
        "| Flight | First blocked condition | Wish | Seconds |",
        "|---|---|---|---:|",
    ]
    for name, a in flights.items():
        views = a.views if a.views is not None else "—"
        seconds = f"{a.settling:.2f}" if a.settling is not None else "—"
        rows.append(
            f"| {name} | {views} | {seconds} | {a.changes} | {a.reason or '—'} | {main_reason(a.waits)} | {main_reason(a.issues)} | {main_reason(a.searches)} |"
        )
        turns.append(
            f"| {name} | {a.turns / 20:.2f} | {a.pictures} | {a.sweeps} | {100 * a.gain:.3f} |"
        )
        for (cause, request), n in a.blocked.most_common():
            blocked.append(f"| {name} | {cause} | {request} | {n / 20:.2f} |")
    return [
        *rows,
        *turns,
        "",
        "Gain uses the preceding wish. The scorer samples every 250 ms. A dash means the explorer did not supply that field.",
        *blocked,
        "",
    ]
