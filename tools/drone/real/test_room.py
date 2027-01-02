"""Private output controls using invented numbers only."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from scipy.spatial.transform import Rotation

import diagnosis
import personal
import private_gate
import room_check
import tum


class Tests(unittest.TestCase):
    def test_commit(self):
        self.assertTrue(
            private_gate.tracker_commit(private_gate.DEFAULT_TRACKER).startswith(
                "f1ab79924"
            )
        )
        for value in ["-h", "HEAD:foo", "@", "1234", "../private"]:
            with self.assertRaises(ValueError):
                private_gate.tracker_commit(value)

    def test_subset(self):
        p = np.zeros((4, 3))
        p[2, 0] = 0.12
        q = Rotation.from_euler("y", [[0], [0], [30], [0]], degrees=True)
        im = np.zeros((480, 640), "u1")
        blob = personal.key(1, p[0], q[0], im, im)
        rec = SimpleNamespace(
            keys={False: [blob]},
            sample=np.arange(4),
            times=np.arange(4) + 4.0,
            pose=(p, q, np.ones(4, bool)),
            feed=np.full((4, 270, 480), 82, "u1"),
        )
        raw = np.full((4, 8), np.nan)
        raw[:2] = [0.05, 0.01, 0, 0, 0, 0, 0, 1]
        raw[1, 1] = 0.06
        stamps = rec.times + tum.LAG
        trace = {
            "r": [[s, 44, 15, 6] for s in stamps],
            "v": [["candidate"]] * 2 + [["no-supported-fit"]] * 2,
            "g": [[s, 10, 3, i + 1] for i, s in enumerate(stamps)],
        }
        rows = list(
            diagnosis.frames(rec, np.ones((4, 2)), (raw, None, None, False), trace)
        )
        data = diagnosis.opportunities(rec, rows, [True, True, True, False])
        self.assertTrue(private_gate.numeric(data))
        self.assertEqual(
            [data[k] for k in ("correct", "placed", "within", "missed")], [3, 2, 1, 1]
        )
        self.assertEqual(data["source"]["phone_scan"], 1)
        self.assertEqual(data["source"]["later_map"], 1)
        for key, x in {
            "features": 44,
            "matches": 15,
            "inliers": 10,
            "match_area_pct": 12.5,
            "inlier_area_pct": 6.25,
            "view_deg": 30,
            "nearest_cm": 12,
            "brightness": 82,
        }.items():
            self.assertEqual(data["miss"][key], [x] * 5)
        self.assertEqual(
            diagnosis.opportunities(rec, rows, [False] * 4)["miss"]["features"], []
        )

    def test_room_preset(self):
        args = room_check.options([])
        self.assertEqual((args.marks, args.roll, args.yaw, args.seed), (7, 18, 9, 812))
        self.assertEqual(args.tracker, private_gate.DEFAULT_TRACKER)
        self.assertEqual(room_check.options(["--gap-cm", "45"]).gap_cm, 45)

    def test_repeatable_wall(self):
        params = (1, 15, 85, 110, 1)
        a = room_check.wall(*params)
        self.assertTrue(np.array_equal(a, room_check.wall(*params)))
        self.assertFalse(np.array_equal(a, room_check.wall(2, *params[1:])))


def compiled():
    """Only through the queue. Share one scratch build across invented tests."""
    import air_plants
    import compose
    import private_reference
    import synthetic

    room_check.cv2.setNumThreads(1)
    with tempfile.TemporaryDirectory(dir=private_reference.MOUNT) as tmp:
        root = Path(tmp)
        compose.CACHE = root / "build"
        exe = compose.build(
            private_gate.tracker_commit(private_gate.DEFAULT_TRACKER),
            compose.resolve("b0046a143"),
        )
        air_plants.run(exe)
        result = room_check.run(exe, root, {})
        comparison = result["prefix"]["depth_helpers"]["offline_subset"]
        assert result["prefix"]["depth_helpers"]["frames"] == 45
        # A second, sparser control tests whether the offline comparison
        # still has enough evidence under larger camera roll.
        other = root / "sparse"
        other.mkdir()
        sparse = room_check.run(exe, other, {"marks": 28, "roll": 24})
        sparse_case = sparse["prefix"]["depth_helpers"]["offline_subset"]
        assert max(comparison["correct"], sparse_case["correct"]) > 0
        assert comparison["missed"] + comparison["placed"] == comparison["correct"]
        # Use an independent generated movie and a sparse model in the same
        # orientation and scale as the private reader, with no input discovery.
        synthetic.make(root / "take")
        synthetic.perfect(root / "model")
        model = root / "model" / "images.txt"
        model.write_text(
            "".join(s + "\n\n" for s in model.read_text().splitlines()[::10])
        )
        source = personal.Input(root / "take", root / "model")
        report = private_gate.replay(source, exe, private_gate.workspace(root / "app"))
        assert private_gate.numeric(report)
        assert "PRIVATE_CANARY" not in json.dumps(report, allow_nan=False)
        for split in ("prefix", "blocks"):
            for mode in ("depth", "pictures"):
                row = report[split][mode + "_helpers"]
                assert sum(row["position_sources"].values()) == row["locks"]
                print(split, mode, row["position_sources"], flush=True)
                policies = report[split][mode + "_scan"]["policies"]
                for rule in policies.values():
                    for ref in ("original", "refined"):
                        assert rule[ref]["wrong"] <= policies["current"][ref]["wrong"]
                    assert rule["free"] + rule["lost"] == policies["current"]["free"]
                    assert (
                        rule["hull"] + rule["hull_lost"] == policies["current"]["hull"]
                    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--compiled"]:
        compiled()
    else:
        unittest.main()
