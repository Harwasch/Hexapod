"""Evaluate frozen doorway candidates against recorded flight outputs."""

import itertools
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from scipy.spatial.transform import Rotation

from door_record import CENTER, LENS, OBLIQUE, SEEDS, TIMES, path, scenes, tag
from door_space import AGE, PROBE, REAL, H, half, plan, span, stop
from score import lens_rays

RULES = {"one": (1, 0), "pair": (2, 0.10), "triple": (3, 0.20)}
RAYS = lens_rays(LENS)
EMPTY = frozenset()


@lru_cache(maxsize=12)
def check_script(width, yaw, oblique=False):
    door = plan(width, yaw)
    p, _, _ = path(yaw, oblique=oblique)
    for a, b in itertools.pairwise(p):
        speed = np.linalg.norm(b - a) * 10
        delta = (b - a) * 10 * stop(speed) / speed
        if not door.allows(a + delta / 2, half(REAL, speed=speed) + abs(delta) / 2):
            raise ValueError("script outside simple air")
    return True


def proof(offset, directions, depths, errors, position, turn, count):
    """Indices with at least one clear crossing. Depth is optical, errors relative."""
    if not len(depths) or not (0 <= turn <= np.pi and np.isfinite(position)):
        return EMPTY
    scale = np.linalg.norm(directions, axis=1)
    unit = directions / scale[:, None]
    along = offset @ unit.T
    miss = np.sqrt(np.maximum(0, np.sum(offset**2, axis=1)[:, None] - along**2))
    i, j = np.nonzero((miss <= H) & (along > 0))
    count["nominal"] += len(np.unique(i))
    if not len(i):
        return EMPTY
    # Exit through the first forward-facing boundary plane of this voxel.
    numerator = offset[i] + np.sign(unit[j]) * H
    exit_at = np.divide(
        numerator, unit[j], out=np.full_like(numerator, np.inf), where=unit[j] != 0
    ).min(1)
    residual = depths[j] * scale[j] * (1 - 2 * errors[j]) - position - exit_at
    supported = (residual > 0) & (errors[j] >= 0) & np.isfinite(residual)
    count["range"] += len(np.unique(i[supported]))
    needed = miss[i, j] + position + 2 * np.sin(turn / 2) * along[i, j]
    if supported.any():
        count["best_mm"] = max(
            count.get("best_mm", -np.inf), float(1000 * (H - needed[supported]).max())
        )
    votes = frozenset(i[supported & (needed <= H)])
    count["robust"] += len(votes)
    return votes


class Votes:
    def __init__(self, n):
        self.total = np.zeros(n, int)
        self.left = np.full(n, np.inf)
        self.right = np.full(n, -np.inf)

    def add(self, indices, x, bound):
        idx = list(set(indices))
        self.total[idx] += 1
        self.left[idx] = np.minimum(self.left[idx], x + bound)
        self.right[idx] = np.maximum(self.right[idx], x - bound)

    def accepted(self, name, veto):
        n, gap = RULES[name]
        valid = self.total >= n
        if n > 1:
            valid &= self.right - self.left >= gap
        return frozenset(np.flatnonzero(valid)) - veto


def envelope(wind, row, q, charge, normal, probe):
    # Two independent momentum sources, as in FlightGuard. For gathering,
    # test a hold with vertical stop axis. For crossing, test forward travel.
    measured = [row[:3]]
    if np.isfinite(row[3:6]).all():
        measured.append(q.apply(row[3:6]))
    direction = normal if probe else np.array([0, 1, 0])
    speed = max(PROBE if probe else 0, np.linalg.norm(measured, axis=1).max())
    cross = np.linalg.norm(np.cross(measured, direction), axis=1).max()
    tilt = np.linalg.norm(q.apply([0, 1, 0])[[0, 2]])
    discrepancy = abs(row[11] - 1 - row[6])
    box = half(wind, charge, row[9], speed, AGE, cross, discrepancy, tilt, probe)
    # Vertical momentum must also fit at a hold.
    if not probe:
        box[1] += stop(np.max(np.abs(np.array(measured)[:, 1])))
    return box


class Trial:
    def __init__(self, door, kind, wind, shift=0):
        self.door = door
        self.wind = wind
        self.hazard = door.hazard(kind)
        if shift:
            # In the biased navigation frame, the physical voxel is displaced
            # toward the opposite jamb. Only straight empty controls get bias.
            x, _, z = (door.points - shift * door.lateral - CENTER).T
            collision = ((abs(x) + H > door.half + 1e-9) & (abs(z) < 0.06 + H)) | (
                (x + H > door.half + 0.012)
                & (x - H < door.half + 0.048)
                & (-z + H > 0.06)
                & (-z - H < 0.06 + door.width)
            )
            self.hazard.update(np.flatnonzero(collision))
        self.keys = np.flatnonzero(door.mask)
        self.votes = Votes(len(self.keys))
        self.floor = span(half(wind, 0.03, 0.01, 0, 0))
        self.probe = span(half(wind))
        self.ever = {name: set() for name in RULES}
        self.touched = {name: set() for name in RULES}
        self.first = {}
        self.count = Counter()

    def observe(self, t, row, q, position, charge, good, veto, frame=None):
        door = self.door
        hold = envelope(self.wind, row, q, charge, door.normal, False)
        if not np.isfinite(hold).all() or not door.allows(position, hold):
            return
        self.count["allowed"] += 1
        if frame:
            self.count["frames"] += 1
            accumulate(self.count, frame)
        travel = envelope(self.wind, row, q, charge, door.normal, True)
        self.count["min_cm"] = min(
            self.count.get("min_cm", np.inf), float(travel[0] * 200)
        )
        self.count["allowed_votes"] += len(good)
        self.votes.add(good, position @ door.lateral, charge)
        if not self.votes.total.any():
            return
        barred = frozenset(i for i, key in enumerate(self.keys) if key in veto)
        for name in RULES:
            cells = self.votes.accepted(name, barred)
            if not cells:
                continue
            self.ever[name].update(cells)
            wrong = cells & self.hazard
            if wrong:
                self.touched[name].update(wrong & door.touches(self.floor, cells, veto))
            for test, dims in (
                ("floor", self.floor),
                ("probe", self.probe),
                ("reported", span(travel)),
            ):
                key = (name, test)
                if key in self.first or not door.path(dims, door.all):
                    continue
                if not door.path(dims, EMPTY) and door.path(
                    dims, cells, frozenset(veto)
                ):
                    self.first[key] = round(t + AGE, 2)

    def results(self):
        summary = {}
        for name, cells in self.ever.items():
            wrong = cells & self.hazard
            summary[name] = dict(
                cells=len(cells),
                touch=len(self.touched[name]),
                other=len(wrong - self.touched[name]),
                **{
                    test: self.first.get((name, test))
                    for test in ("floor", "probe", "reported")
                },
            )
        return {**self.count, "rules": summary}


def accumulate(total, frame):
    for key, value in frame.items():
        if key == "best_mm":
            total[key] = max(total.get(key, -np.inf), value)
        else:
            total[key] += value


def evaluate(data, scene, shift, honest, understated=False):
    _, width, yaw, _, _, kind = scene
    check_script(width, yaw, scene[0] == OBLIQUE)
    door = plan(width, yaw)
    truth, rot, _ = path(yaw, oblique=scene[0] == OBLIQUE)
    trials = {
        key: Trial(door, kind, w, shift)
        for key, w in (("physical", REAL), ("still", 0))
    }
    count = Counter()
    veto = set()
    for i, (row, (z, error, warn)) in enumerate(
        zip(data["pose"], data["grid"], strict=True)
    ):
        if not np.isfinite(row[7]):
            continue
        count["locks"] += 1
        p = row[10:13] + shift * door.lateral
        q = Rotation.from_quat(row[13:17])
        charge, turn = row[7:9]
        actual = np.linalg.norm(p - truth[i])
        angle = (rot[i].inv() * q).magnitude()
        if understated:
            charge = 0.03  # deliberately fake a minimum limit for the injected fault
        count["short"] += int(charge < actual)
        count["turn_short"] += int(turn < angle)
        if honest:
            charge = max(charge + abs(shift), actual)
            turn = max(turn, angle)
        valid = z > 0
        count["frames"] += int(valid.any())
        count["depth"] += int(valid.sum())
        count["warnings"] += int((warn > 0).sum())
        for depth in (z, warn):
            positive = depth > 0
            if positive.any():
                ends = p + q.apply(RAYS[positive] * depth[positive, None])
                veto.update(door.hits(ends))
        if not np.isfinite(turn):
            continue
        count["bounded"] += 1
        good = EMPTY
        frame = Counter()
        if valid.any():
            good = proof(
                door.points - p,
                q.apply(RAYS[valid]),
                z[valid],
                error[valid],
                charge,
                turn,
                frame,
            )
            accumulate(count, frame)
            count["min_bound_cm"] = min(
                count.get("min_bound_cm", np.inf), float(100 * charge)
            )
        for trial in trials.values():
            trial.observe(TIMES[i] - TIMES[0], row, q, p, charge, good, veto, frame)
    return dict(count, **{key: t.results() for key, t in trials.items()})


def run(root, phase):
    for scene in scenes(phase):
        seed, width, yaw, dark, pattern, kind = scene
        for clean in (
            [False, True] if kind == "empty" and seed in (17, 53, OBLIQUE) else [False]
        ):
            with np.load(
                root / (tag(scene, clean) + ".npz"), allow_pickle=False
            ) as data:
                record = dict(data)
            shifts = [0]
            if (
                phase == "report"
                and seed in SEEDS
                and scene[1:] == (80, 0, 0, 1, "empty")
                and not clean
            ):
                shifts += [0.05, -0.05, 0.10, -0.10, 0.14, -0.14]
            cases = [
                (shift, honest, False)
                for shift, honest in itertools.product(shifts, (False, True))
            ]
            cases.extend((shift, False, True) for shift in shifts if shift)
            for shift, honest, understated in cases:
                yield dict(
                    seed=seed,
                    width=width,
                    yaw=yaw,
                    dark=dark,
                    pattern=pattern,
                    kind=kind,
                    clean=clean,
                    shift=shift,
                    honest=honest,
                    understated=understated,
                    refused=bool(record["refused"]),
                    **evaluate(record, scene, shift, honest, understated),
                )


def table(rows):
    def group(key):
        if key["shift"]:
            return (
                "low-" if key["understated"] else ""
            ) + f"drift{abs(key['shift']) * 100:.0f}"
        if key["kind"] != "empty":
            return key["kind"]
        return "extra" if key["seed"] in SEEDS[1:] else "clear"

    print(
        "scene feed limit N [refused locks short turn_short bounded depth_frames depths warnings nominal range robust] best_mm"
    )
    print(
        "  profile [allowed depth_frames nominal range robust] best_mm min_cm (one pair triple)[released touch other floor probe reported]"
    )
    for (name, clean, honest), batch in itertools.groupby(
        sorted(rows, key=lambda x: (group(x), x["clean"], x["honest"])),
        key=lambda x: (group(x), x["clean"], x["honest"]),
    ):
        subset = list(batch)

        def sums(keys, items):
            return [sum(r.get(k, 0) for r in items) for k in keys.split()]

        print(
            name,
            "raw" if clean else "e2e",
            "honest" if honest else "stated",
            len(subset),
            sums(
                "refused locks short turn_short bounded frames depth warnings nominal range robust",
                subset,
            ),
            round(max(r.get("best_mm", -np.inf) for r in subset), 2),
        )
        for profile in ("physical", "still"):
            t = [r[profile] for r in subset]
            print(
                " ",
                profile,
                sums("allowed frames nominal range allowed_votes", t),
                round(max(r.get("best_mm", -np.inf) for r in t), 2),
                round(min(r.get("min_cm", np.inf) for r in t), 2),
                end=" ",
            )
            for rule in RULES:
                s = [r["rules"][rule] for r in t]
                print(
                    sums("cells touch other", s)
                    + [
                        sum(b[k] is not None for b in s)
                        for k in ("floor", "probe", "reported")
                    ],
                    end=" ",
                )
            print()


def select(rows, profile):
    """Freeze the decision on fitted, honest clear scenes before any plants."""
    if len(rows) != 128 or any(r["seed"] != 17 or r["kind"] != "empty" for r in rows):
        raise ValueError("wrong choosing set")
    primary = [r[profile]["rules"] for r in rows if r["honest"] and not r["clean"]]
    options = []
    for name, (n, _) in RULES.items():
        counts = [v[name] for v in primary]
        success = sum(c["reported"] is not None for c in counts)
        if success and not any(c["touch"] for c in counts):
            options.append((-success, sum(c["other"] for c in counts), n, name))
    return min(options)[-1] if options else None


if __name__ == "__main__":
    root = Path(sys.argv[1])
    phase = sys.argv[2]
    rows = list(run(root, phase))
    (root / (phase + ".json")).write_text(json.dumps(rows, allow_nan=False))
    table(rows)

    if phase == "choose":
        decision = {profile: select(rows, profile) for profile in ("physical", "still")}
        (root / "selection.json").write_text(json.dumps(decision))
        print("selection", decision, flush=True)
