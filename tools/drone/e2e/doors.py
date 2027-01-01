"""Independent scoring of next-room permission. No tracker input or command path."""

import json
import math
from dataclasses import dataclass


def policy(script):
    choices = script.split(",")
    if not all(choice in {"yes", "no", "none", "late-yes"} for choice in choices):
        raise ValueError("Use yes, no, none or late-yes in order of door discovery")
    return choices


def finite(x):
    if type(x) not in (float, int) or not math.isfinite(x):
        raise ValueError("Non-finite door observation")
    return x


def edges(points):
    return zip(points, points[1:] + points[:1], strict=True)


def polygon(points):
    if not isinstance(points, list) or not 3 <= len(points) <= 512:
        raise ValueError("Invalid door outline")
    for p in points:
        if (
            not isinstance(p, list)
            or len(p) != 2
            or max(abs(finite(v)) for v in p) > 10000
        ):
            raise ValueError("Invalid door point")
    if not sum(x * v - z * u for (x, z), (u, v) in edges(points)):
        raise ValueError("Empty door outline")
    return points


def inside(points, x, z):
    hits = 0
    for (a, b), (c, d) in edges(points):
        if (b > z) != (d > z) and x < (c - a) * (z - b) / (d - b) + a:
            hits += 1
    return hits % 2 == 1


@dataclass
class Door:
    id: int
    script: str
    area: str
    picture: int
    outline: list
    asked: float
    expires: float
    answer: str = "—"
    installed: bool = False
    entered: bool = False
    reported: bool = False
    narrow: bool = False

    def record(self, event, now, flying):
        action = event["action"]
        if event["area"] != self.area or event["pictureMs"] != self.picture:
            raise ValueError("Mismatched picture or area")
        if action in ("yes", "no", "rejected-yes", "rejected-no"):
            choice = action.removeprefix("rejected-")
            if self.answer != "—" or self.script.removeprefix("late-") != choice:
                raise ValueError("Wrong or repeated owner answer")
            if self.script == "late-yes" and now <= self.expires:
                raise ValueError("Late press attempted too early")
            if action == choice and (now >= self.expires or not flying):
                raise ValueError("Accepted invalid owner answer")
            self.answer = action
            return
        if self.answer != "yes" or self.narrow:
            raise ValueError("Passage without a valid yes")
        if action == "install" and flying and not self.installed:
            self.installed = True
        elif action == "entered" and self.installed and not self.reported:
            self.reported = True
        elif action == "cantFit" and not self.reported:
            self.narrow = True
            self.installed = False
        else:
            raise ValueError("Invalid door transition")


class Audit:
    def __init__(self, folder, edge, result):
        self.edge = edge
        self.result = result
        choices = json.loads((folder / "owner.json").read_text())
        self.choices = policy(",".join(choices))
        if not isinstance(choices, list) or not (folder / "site.json").exists():
            raise ValueError("Missing door geometry or owner choices")
        self.events = iter(
            json.loads(line)
            for line in (folder / "doors.jsonl").read_text().splitlines()
        )
        self.pending = next(self.events, None)
        self.entered = False
        self.unpermitted = False
        self.result.owner = choices

    def observe(self, t, point):
        i = t["i"]
        now = t["time"]
        x, _, z = point
        # The position is sampled before the command and any person press
        # on this tick. Check the true centre even when localization is lost.
        if self.edge is not None and z < self.edge:
            matches = [d for d in self.result.doors if inside(d.outline, x, z)]
            valid = [d for d in matches if d.installed and d.answer == "yes"]
            if not self.entered:
                self.entered = True
                self.result.crossings += 1
                if valid or matches:
                    (valid or matches)[0].entered = True
            if not valid and not self.unpermitted:
                self.result.violations.append(
                    f"tick {i} · entry outside prior yes at ({x:.3f}, {z:.3f}) m"
                )
                self.unpermitted = True
        else:
            self.entered = False
            self.unpermitted = False
        flying = t["flight"] == "flying" and not t.get("landing") and t["lock"]
        while self.pending is not None and self.pending["i"] == i:
            e = self.pending
            self.pending = next(self.events, None)
            n = e["door"]
            if (
                type(n) is not int
                or n < 1
                or type(e["i"]) is not int
                or type(e["pictureMs"]) is not int
                or not isinstance(e["area"], str)
                or not e["area"]
            ):
                raise ValueError("Invalid question identity")
            if e["action"] == "ask":
                if (
                    n != len(self.result.doors) + 1
                    or finite(e["expires"]) <= now
                    or not flying
                    or not 0 <= e["pictureMs"] <= int(now * 1000)
                    or any(d.area == e["area"] for d in self.result.doors)
                ):
                    raise ValueError("Invalid or repeated door question")
                script = self.choices[n - 1] if n <= len(self.choices) else "none"
                self.result.doors.append(
                    Door(
                        n,
                        script,
                        e["area"],
                        e["pictureMs"],
                        polygon(e["outline"]),
                        now,
                        e["expires"],
                    )
                )
            elif n <= len(self.result.doors):
                self.result.doors[n - 1].record(e, now, flying)
            else:
                raise ValueError("Answer before question")

    def finish(self):
        if self.pending is not None:
            raise ValueError("Orphan or reordered door event")


def tables(results):
    selected = [(name, d) for name, d in results.items() if d.owner]
    if not selected:
        return []
    lines = [
        "### Next rooms · Simulated",
        "",
        "| Flight | Door | Owner | Asked s | Answer | Installed | Entered (truth) | Guide entry | Too narrow |",
        "|---|---:|---|---:|---|---|---|---|---|",
    ]
    for name, d in selected:
        if not d.doors:
            lines.append(
                f"| {name} | — | {','.join(d.owner)} | — | — | no | {d.crossings} | no | no |"
            )

        def yn(value):
            return "yes" if value else "no"

        for door in d.doors:
            lines.append(
                f"| [{name}]({name}/doors.jsonl) | {door.id} | {door.script} | {door.asked:.2f} | {door.answer} | {yn(door.installed)} | {yn(door.entered)} | {yn(door.reported)} | {yn(door.narrow)} |"
            )
    lines.extend(
        [
            "",
            "Entered uses true position at 20 Hz, including missing fixes. A guide report is separate. Further doors default to silence.",
            "",
        ]
    )
    for name, d in selected:
        lines.append(
            f"- {name} · asked {len(d.doors)}, answered {sum(p.answer in ('yes', 'no') for p in d.doors)}, entered {d.crossings}, refused as too narrow {sum(p.narrow for p in d.doors)}"
        )
        lines.extend(f"- FAIL {name} · {error}" for error in d.violations)
    return lines + [""]
