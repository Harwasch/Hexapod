"""Truth is opened only here. Aggregate recorded pictures and independent flights separately."""

import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import rules
from collect import CHECK, DEV


def gap(t, missing):
    edges = np.diff(np.r_[0, missing, 0])
    end = np.r_[t, t[-1] + 0.1]
    return (end[edges == -1] - end[edges == 1]).max(initial=0.0)


def outcomes(p, truth, ok, span, limit, turn):
    err = np.linalg.norm(p[:, :3] - truth[:, :3], axis=1)
    rad = (rules.orientations(p).inv() * rules.orientations(truth)).magnitude()
    issued = np.isfinite(span)
    over = (err > limit) | (rad > turn)
    right = ok & issued & ~over & (err <= 0.2) & (rad <= np.deg2rad(5))
    return (
        right,
        ~issued,
        ok & issued & ~right,
        issued & ~ok,
        ok & issued & over,
        err,
        rad,
    )


class Scores:
    def __init__(self):
        self.count = np.zeros(9, int)
        self.gap = self.blackout = self.silent = 0.0
        self.first = []
        self.values = []

    def add(self, t, mask, outcome, span, limit, turn, ref, blackout, period):
        right, silent, wrong, unknown, over, err, rad = outcome
        valid = (right | wrong) & mask
        if not mask.any():
            return
        self.count += [
            *(
                (v & mask).sum()
                for v in [right, silent, wrong, unknown, over, right & ref]
            ),
            1,
            int(valid.any()),
            int((wrong & mask).any()),
        ]
        self.gap = max(self.gap, gap(t, mask & ~right))
        self.silent = max(self.silent, gap(t, mask & silent))
        first = np.flatnonzero(valid)
        self.blackout = max(
            self.blackout,
            blackout + (t[first[0]] - t[0] if len(first) else t[-1] + 0.1 - t[0]),
        )
        if len(first):
            self.first.append(t[first[0]] - t[np.flatnonzero(mask)[0]])
            self.values.append(
                np.array(
                    [
                        v[valid]
                        for v in (
                            span,
                            err,
                            limit,
                            np.rad2deg(rad),
                            np.rad2deg(turn),
                            err / period,
                        )
                    ]
                )
            )

    def row(self):
        result = dict(
            zip(
                [
                    "right",
                    "silent",
                    "wrong",
                    "unknown",
                    "over",
                    "retained",
                    "trials",
                    "issuing",
                    "failed",
                ],
                self.count,
                strict=True,
            )
        )
        result.update(gap=self.gap, silentGap=self.silent, maxCold=self.blackout)
        if self.values:
            result["first50"] = np.median(self.first)
            v = np.concatenate(self.values, axis=1)
            for key, values in zip(
                ["span", "err", "limit", "deg", "turn"], v[:5], strict=True
            ):
                if np.isfinite(values).all():
                    result[key + "50"] = np.median(values)
                    result[key + "Max"] = max(values)
            result["nearStep"] = int((v[5] >= 0.75).sum())
        return {
            key: round(x, 6) if isinstance(x, float | np.floating) else x
            for key, x in result.items()
        }


def audit(data, m):
    i, j, _, _, eps, angle = m
    d, a = rules.residual(data["truth"], m)
    use = data["ok"][i] & data["ok"][j]
    return np.array([use.sum(), (use & (d > eps)).sum(), (use & (a > angle)).sum()])


def score(root, names):
    totals = defaultdict(Scores)
    checks = {}
    for name in names:
        with np.load(root / f"{name}.npz") as file:
            data = dict(file)
        sim = isinstance(name, int)
        t, ok, truth, witness, mask = [
            data[k] for k in ["t", "ok", "truth", "witness", "cover"]
        ]
        m = rules.motion(t, data["packet"])
        tag = str(data["scene"])
        checks[tag] = checks.get(tag, np.zeros(3, int)) + audit(data, m)
        keys = ["split", "attack"] if sim else ["full", "split"]
        ref = np.zeros(len(t), bool)
        for mode in keys:
            p = data[mode]
            for rule, span, limit, turn in rules.evaluate(t, m, p, witness, mode):
                out = outcomes(p, truth, ok, span, limit, turn)
                if rule == "full":
                    ref = out[0]
                if sim:
                    scope = "forced" if mode == "attack" else "natural"
                    groups = ["sim", tag, f"period{round(100 * float(data['period']))}"]
                    for group in groups:
                        totals[scope, group, rule].add(
                            t,
                            mask,
                            out,
                            span,
                            limit,
                            turn,
                            ref,
                            t[0],
                            float(data["period"]),
                        )
                else:
                    groups = [tag, "dev" if tag in DEV else "check", "eight"]
                    if tag not in ("1_floor", "1_desk2"):
                        groups.append("six")
                    for scope, use in (
                        ("covered", mask),
                        ("all", np.ones(len(t), bool)),
                    ):
                        for group in groups:
                            totals[scope, group, rule].add(
                                t, use, out, span, limit, turn, ref, 0, np.inf
                            )
    for key, counts in checks.items():
        print(key, "packet pairs, position misses, turn misses", *counts)
    return [
        {"scope": scope, "group": group, "rule": rule, **v.row()}
        for (scope, group, rule), v in totals.items()
    ]


def choose(rows):
    def rank(row):
        return (row["right"], *map(float, row["rule"].split("-")))

    # No wrong anywhere on development. Prefer retained coverage, then
    # more pictures, stronger baseline, larger uniqueness margin.
    valid = {
        r["rule"]
        for r in rows
        if r["scope"] == "all" and r["group"] == "dev" and not r["wrong"] + r["unknown"]
    }
    return max(
        (
            r
            for r in rows
            if r["scope"] == "covered"
            and r["group"] == "dev"
            and r["rule"].count("-") == 2
            and r["rule"] in valid
        ),
        key=rank,
    )


def main(root, phase):
    names = {"dev": DEV, "check": DEV + CHECK, "sim": range(576)}[phase]
    rows = score(root, names)
    if phase != "sim":
        print("development selection", choose(rows))
    with (root / f"{phase}.csv").open("w") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for row in rows for k in row))
        )
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
