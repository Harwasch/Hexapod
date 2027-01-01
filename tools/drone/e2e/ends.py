"""Describe physical endings using applied commands, never a delayed acknowledgement."""

import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import exits
import wall_mode


def registered(t):
    stamp = t.get("viewTime")
    since = t.get("proofSince")
    return (
        t.get("mapOnly") is False
        and t.get("lock") is True
        and type(t.get("n")) is int
        and t["n"] >= 0
        and t.get("twiceSeen") == 64
        and type(stamp) in (float, int)
        and stamp == t.get("stamp")
        and type(since) in (float, int)
        and 0 <= since < stamp
        and 0 <= t["time"] - stamp <= 0.15
        and t["time"] - since <= 1
    )


def trigger(t):
    audit = t["descent"]
    why = audit["latch"]
    if why == "battery":
        if audit.get("reserveReached"):
            return "guard reserve"
        if t.get("budget") is None:
            return "guard missing return budget"
        return "guard return margin"
    if why in {"explorer", "aircraft", "operatorLand", "stopped"}:
        return why
    return f"guard {why}"


@dataclass
class Ending:
    count: int = 0
    origin: tuple | None = None
    last: float | None = None
    latch: float | None = None
    cause: str = "—"
    command: dict | None = None
    descent: float | None = None
    who: str = "—"
    action: str = "—"
    proof: str = "—"
    final: float | None = None
    offset: float | None = None
    status: str = "missing"

    def observe(self, t):
        i = t["i"]
        now = t.get("time", i / 20)
        if (
            i != self.count
            or not math.isfinite(now)
            or (
                self.last is not None
                and not math.isclose(now - self.last, 0.05, abs_tol=1e-7)
            )
        ):
            raise ValueError("Missing or reordered flight tick")
        self.last = now
        self.count += 1
        x, _, z = t["truth"]
        if not all(math.isfinite(v) for v in t["truth"]):
            raise ValueError("Invalid end position")
        if self.origin is None:
            self.origin = x, z
        self.final = math.dist(self.origin, (x, z))
        # drive() follows the logged decision. The joined plant enters
        # landing immediately on LAND. A later guard retry cannot take
        # credit for an autonomous aircraft descent.
        if self.descent is None and t["flight"] == "landing":
            self.descent = now
            self.offset = self.final
            self.who, self.action, self.proof = (
                "aircraft",
                "automatic",
                "no guard proof",
            )
            if self.command is not None:
                sent, start, offset = self.command
                self.descent, self.offset = start, offset
                self.describe(sent)
        self.command = None
        audit = t.get("descent", {})
        if not audit.get("applied", True):
            return
        if self.latch is None and audit.get("latch") and self.descent is None:
            self.latch, self.cause = now, trigger(t)
            self.proof = audit["evidence"]
        if t.get("action") in ("land", "confirmLanding", "forceLand"):
            if t["flight"] in ("takingOff", "flying"):
                self.command = t, now, self.final
            elif (
                t["flight"] == "landing"
                and t["action"] != "land"
                and self.who != "aircraft"
            ):
                self.describe(t)

    def describe(self, t):
        audit = t.get("descent", {})
        self.action = t["action"]
        self.who = "guard"
        if audit.get("overrideReason"):
            self.who += " · " + audit["overrideReason"]
        elif self.cause != "—":
            self.who = (
                self.cause
                if self.cause.startswith("guard ")
                else "guard · " + self.cause
            )
        elif not audit and t.get("reason"):
            self.who += " · " + t["reason"]
        proof = audit.get("evidence", "unknown")
        if proof == "person":
            if (
                audit.get("latch") != "operatorLand"
                or self.action != "land"
                or audit.get("overrideReason")
            ):
                raise ValueError("Invalid personal landing confirmation")
            self.proof = "person"
            return
        if t.get("help") == "landingSiteUnverified" and proof != "no LandingView":
            proof = "unverified"
        if proof == "registered picture":
            if not registered(t) or self.action != "land" or t.get("help"):
                raise ValueError("Uncorroborated landing proof")
            self.proof = proof
        elif proof == "carried proof":
            if (
                self.action != "confirmLanding"
                or t.get("mapOnly") is not False
                or t.get("carriedProof") is not True
            ):
                raise ValueError("Uncorroborated carried proof")
            self.proof = proof
        elif proof == "proved shaft":
            age = audit.get("shaftAge")
            if (
                age is None
                or not 0 <= age <= 0.5
                or not t.get("lock")
                or audit.get("overrideReason")
            ):
                raise ValueError("Uncorroborated landing proof")
            self.proof = proof
        elif proof in ("unverified", "no LandingView", "view supplied"):
            self.proof = "forced · " + proof
        else:
            self.proof = "unknown"

    def finish(self, outcome):
        if self.last is None or outcome.get("time", self.last) != self.last:
            raise ValueError("Incomplete end of flight")
        if outcome.get("truncated"):
            self.status = "truncated"
        elif outcome.get("landed"):
            self.status = "landed" if self.descent is not None else "landing unseen"
        elif outcome.get("launch") is None:
            self.status = "no launch"
        else:
            self.status = "unfinished"
        return self

    @property
    def wait(self):
        if self.latch is None:
            return None
        return (self.descent if self.descent is not None else self.last) - self.latch


def number(value):
    return "—" if value is None else f"{value:.2f}"


def tables(flights):
    lines = [
        "",
        "### Landing · Simulated · real tracker",
        "",
        "| Flight | End | Latch | Descent by | Command | Ground evidence | Wait after latch s | At descent m | Final m |",
        "|---|---|---|---|---|---|---:|---:|---:|",
    ]
    groups = Counter()
    for name, e in flights.items():
        key = e.status, e.cause, e.who, e.action, e.proof
        groups[key] += 1
        wait = number(e.wait)
        if e.wait is not None and e.descent is None:
            wait = "≥" + wait
        lines.append(
            "| "
            + " | ".join([name, *key, wait, number(e.offset), number(e.final)])
            + " |"
        )
    lines.extend(
        [
            "",
            "### Ends",
            "",
            "| End | Latch | Descent by | Command | Ground evidence | Flights |",
            "|---|---|---|---|---|---:|",
        ]
    )
    for group, n in groups.most_common():
        lines.append("| " + " | ".join([*group, str(n)]) + " |")
    lines.extend(
        [
            "",
            "Distances are horizontal from launch. Wait starts at the guard’s internal latch, excluding diversion search. A lower bound marks a hold still in progress. Forced means descent without ground proof. Only forceLand overrides landing protection. A proved shaft records the guard’s fresh map check. Simulation cannot establish that real ground is safe.",
            "",
        ]
    )
    return lines


def replay(root):
    flights = {}
    folders = []
    for path in sorted(root.glob("*/ticks.jsonl")):
        folder = path.parent
        folders.append(folder)
        if exits.invalid(folder):
            continue
        end = Ending()
        flights[folder.name] = end
        outcome = folder / "outcome.json"
        if outcome.is_file():
            result = json.loads(outcome.read_text())
            if result.get("tracker") != "DroneTracker":
                raise ValueError(f"Expected real tracker in {folder}")
            with path.open() as stream:
                for line in stream:
                    end.observe(json.loads(line))
            end.finish(result)
    if not folders:
        raise ValueError("No guarded traces")
    return wall_mode.label(
        "\n".join([*exits.tables(folders), *tables(flights)]), wall_mode.common(folders)
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(replay(parser.parse_args().root))
