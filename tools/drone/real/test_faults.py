"""No input discovery. All test data are invented."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import json
from itertools import product

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import capture
import faults
import personal
import private_gate
import score


def planted(kind, exe=None, counterfactual=None):
    # Test the same 16 cm cube at 104 cm with a fresh independent scene
    # for each intervention. The scan looks straight through its centre.
    rec = personal.Run.__new__(personal.Run)
    personal.set_lens(rec, np.array([1.0, 16 / 9, 318.5 / 640, 180.5 / 360]))
    eye = Rotation.identity()
    camera = np.array([0.08, 0.08, 0.0])
    cell = (0, 0, -7)
    code = int(score.cell_id(cell)[0])
    mono = kind == "pair_depth"
    n = 6
    rec.feed = np.zeros((n, 270, 480), "u1")
    rec.sample = np.arange(n)
    rec.times = 3.1 + np.arange(n) * 0.1
    rec.all_depth = rec.sample
    rec.refined = kind in ("drift", "sparse", "stable")
    rec.keys = {False: [], True: []}
    rec.sensor = []
    rec.partners = []
    votes = []
    for j in range(3):
        t = 1.2 + j * 0.3
        scan = np.full((81, 144), 2.4, "f")
        if kind == "edge_mix":
            # A 3x3 plateau of intermediate mixed depths passes the
            # original filter. The foreground and background border it.
            scan[:, :70] = 0.65
            scan[39:42, 70:73] = 1.55
        if kind == "ambiguous_return" and j == 2:
            scan[38:43, 69:74] = 0
        if mono:
            scan[:] = 1.04
        rec.sensor.append(scan)
        z = personal.scan_view(capture.screened(scan), cv2.INTER_NEAREST_EXACT)
        im = np.full(z.shape, 120, "u1")
        origin = camera + [0.2 * j if mono else 0, 0, 0]
        rec.keys[False].append(personal.key(t, origin, eye, im, z))
        rec.keys[True].append(personal.key(t, origin, eye, im, np.full_like(z, 2.4)))
        rec.partners.append(np.full(z.shape, 1 if j == 0 else 0, np.int16))
        if j == 0 or not mono:
            x = 300 if kind == "ambiguous_return" and j == 2 else 318
            votes.append((t, int(j == 0), np.array([240 * 640 + x])))
    positions = np.tile(camera, (n, 1))
    q = Rotation.identity(n)
    ok = np.ones(n, bool)
    rec.labels = np.zeros((n, 2304), "u1")
    rec.luma = np.full((n, 2304), 15 if kind == "dark" else 120, "u1")
    grid = np.zeros_like(rec.labels, dtype=np.uint16)
    for i in range(n):
        actual = np.full((81, 144), 1.04, "f")
        if kind == "thin":
            actual[:, :68] = 2.4
            actual[:, 76:] = 2.4
        if kind == "moved" and i < 3:
            actual[:] = 2.4
        if kind == "box":
            # Finite front face traverses a stationary camera's view.
            actual[:] = 2.4
            left = 8 if i < 3 else 54
            actual[22:59, left : left + 36] = 1.04
        if kind == "corner":
            actual[:] = 1.09
            positions[i] += [0.047, 0.057, 0.0]
        z, labels = personal.surfaces(actual, rec.flight, eye, 0.6)
        grid[i] = np.rint(personal.flatten(z) * 5000)
        rec.labels[i] = personal.flatten(labels)
        if kind == "corner":
            # Only one visible spot of the plane on the far corner.
            grid[i, :] = 0
            grid[i, 18 * 64 + 32] = 5450
    rec.truth = np.stack([grid, grid])
    rec.phone_pose = rec.phone_arrival = (positions, q, ok)
    corrected = positions.copy()
    if kind in ("drift", "sparse"):
        corrected[:, 2] += 0.14
    rec.pose = rec.arrival = (corrected, q, rec.sample == 0 if kind == "sparse" else ok)
    ref = faults.solid_set(rec, rec.pose, rec.directions)
    audit = faults.CellAudit(rec, ref)
    trace = {"targets": audit.targets}
    if exe:
        out = score.run(exe, rec, True, mono, False, audit=trace)
        if counterfactual is not None:
            import air

            details = air.evaluate(rec, mono, {cell}, trace, {"original": {code}})
            counterfactual.update(
                {name: row["original"]["wrong"] for name, row in details.items()}
            )
        if cell not in set(map(tuple, out[2][:, :3])):
            raise AssertionError("planted cube was not freed")
    else:
        trace.update(votes={code: votes}, blocked={(0, 0, -8)})
    audit.scan(mono)
    a = faults.evidence(rec, rec.phone_pose, rec.directions, {code})
    b = faults.evidence(rec, rec.pose, rec.directions, {code}) if rec.refined else {}
    result = audit.summarize({cell: code}, a, b, trace, False, None, {cell})
    if not private_gate.numeric(result):
        raise AssertionError("non-numeric")
    json.dumps(result, allow_nan=False)
    return result


class Tests(unittest.TestCase):
    def test_plants(self):
        for cause in faults.CAUSES:
            with self.subTest(label=cause):
                result = planted(cause)
                self.assertEqual(result["cause"][cause], 1, result)
                self.assertEqual(result["later_two"], 1)
                self.assertEqual(result["behind"], 1)
                self.assertEqual(result["opening_sources"], 1)
                self.assertEqual(result["cells_per_source"], [1] * 5)
                self.assertEqual(result["hull_cause"][cause], 1)
                self.assertEqual(result["far_cause"][cause], 1)
                if cause == "pair_depth":
                    self.assertEqual(result["stereo_baseline"]["15_25"], 1)

    def test_box_enters_cell(self):
        result = planted("box")
        self.assertEqual(result["cause"]["moved"], 1)
        self.assertEqual(result["quantiles"]["later_solid_exposures"][0], 3)

    def test_sparse_is_not_a_correction(self):
        self.assertEqual(planted("sparse")["insufficient_common"], 1)
        self.assertEqual(planted("stable")["still_wrong"], 1)
        self.assertEqual(planted("drift")["cleared_on_common"], 1)

    def test_guard_footprint(self):
        box = set(product(range(4), range(2), range(4)))
        self.assertFalse(faults.local_hull(box, faults.RECOVERY))
        self.assertEqual(faults.local_hull(box), box)
        box.remove((1, 1, 3))
        self.assertEqual(faults.local_hull(box), set())

    def test_paired_excess(self):
        q = Rotation.identity(5)
        valid = np.ones(5, bool)
        a = np.zeros((5, 3))
        a[:, 0] = [0.13, 0.12, 0.14, 0.04, 0.12]
        b = a.copy()
        b[0, 0] = 0.08
        b[1, 1] = 0.04
        b[3, 0] = 0.13
        raw = np.zeros((5, 8))
        raw[:, 0] = 0.10
        result = faults.comparisons(raw, (a, q, valid), (b, q, np.arange(5) < 4), valid)
        match = result["paired"]
        self.assertEqual(result["over"], 4)
        self.assertEqual(match["missing_phone_over"], 1)
        self.assertEqual(match["resolved"], 1)
        self.assertEqual(match["persisted"], 2)
        self.assertEqual(match["introduced"], 1)
        self.assertEqual(match["removed_cm"], 3)
        self.assertAlmostEqual(match["removed_pct"], 33.333)
        self.assertGreater(match["upper_pct"], match["removed_pct"])

    def test_scan_transitions(self):
        # Reopened cell, including two old votes before the new obstruction.
        audit = {"targets": {0}}
        rows = [
            b"c 0 0 0 1 1 1 2",
            b"c 0 0 0 2 0 3",
            b"b 0 0 0",
            b"b 1 0 0",
            b"c 0 0 0 3 0 1",
            b"c 0 0 0 4 0 4",
            b"c 0 0 0 5 1 2 5",
            b"c 0 0 0 6 0 7",
            b"end 0",
        ]
        score.parse(rows, [], 0, audit)
        self.assertEqual(audit["blocked"], {(1, 0, 0)})
        self.assertEqual(audit["support"], {0: 4})
        self.assertEqual([x[0] for x in audit["votes"][0]], [3, 4, 5, 6])
        self.assertEqual(sum(len(x[2]) for x in audit["votes"][0]), 5)
        self.assertEqual(sum(x[1] for x in audit["votes"][0]), 1)


def compiled():
    # Only run from the queue. No command-line input path or discovery.
    import compose
    import private_reference
    import synthetic

    with tempfile.TemporaryDirectory(dir=private_reference.MOUNT) as scratch:
        root = Path(scratch)
        work = private_gate.workspace(root / "results")
        compose.CACHE = work / "build"
        exe = compose.build(compose.resolve("e24edbfc2"), compose.resolve("b0046a143"))
        for cause in faults.CAUSES:
            summary = planted(cause, exe)
            print(
                cause,
                summary["cause"],
                summary["quantiles"]["release_rays"],
                flush=True,
            )
            if summary["cause"][cause] != 1:
                raise AssertionError(summary)
        synthetic.make(root / "take")
        synthetic.perfect(root / "reference")
        poses = root / "reference" / "images.txt"
        lines = poses.read_text().splitlines(keepends=True)
        poses.write_text("".join(row + "\n" for row in lines[::10]))
        source = personal.Input(root / "take", root / "reference")
        result = private_gate.replay(source, exe, work)
        if not private_gate.numeric(result) or "PRIVATE_CANARY" in json.dumps(
            result, allow_nan=False
        ):
            raise AssertionError("privacy")
        for split in ("prefix", "blocks"):
            for mode in ("depth", "pictures"):
                row = result[split][mode + "_helpers"]
                pos = row["diagnosis"]["position"]["exposure"]
                scan = result[split][mode + "_scan"]
                original = scan["original"]
                if sum(original["cause"].values()) != original["count"] or any(
                    sum(x["over"] for x in pos[axis].values()) != pos["all"]["over"]
                    for axis in ("age_s", "nearest_cm")
                ):
                    raise AssertionError("denominator")
                print(
                    split,
                    mode,
                    original["count"],
                    scan["refined"]["count"],
                    pos["all"],
                    flush=True,
                )


if __name__ == "__main__":
    cv2.setNumThreads(1)
    if sys.argv[1:] == ["--compiled"]:
        compiled()
    else:
        unittest.main()
