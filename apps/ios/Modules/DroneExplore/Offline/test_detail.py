import unittest
from math import pi

from detail_report import close_pairs, rates, target_class


class Details(unittest.TestCase):
    def test_second_view_needs_parallax_and_clear_ray(self):
        a = {"rotation": [0, 0, 0, 1], "position": [-0.55, 1, 2.1]}
        b = {**a, "position": [0.55, 1, 2.1]}
        p = (0.0, 0.0, 0.0)
        self.assertEqual(close_pairs([p], [], [a, a]), {})
        b["position"] = [0.55, 1, 1.93]
        a["position"] = [-0.55, 1, 1.93]
        # At zero pitch 1.93 m away the point is just below frame.
        self.assertEqual(close_pairs([p], [], [a, b]), {})
        a["position"] = [-0.55, 0.95, 1.95]
        b["position"] = [0.55, 0.95, 1.95]
        self.assertEqual(close_pairs([p], [], [a, b]), {p: (0, 1)})
        self.assertEqual(
            close_pairs([p], [(1, "wood", [0.1, 0.1, 0.5], [0.6, 1, 2])], [a, b]), {}
        )
        self.assertEqual(
            close_pairs([p], [], [a, {**b, "position": [0.55, 0.95, 3]}]), {}
        )

    def test_actual_turns_and_top_class(self):
        self.assertEqual(rates([0, 0, pi / 2, pi]), (0, 180))
        self.assertEqual(rates([pi / 2, pi]), (90, 180))
        self.assertEqual(
            target_class((1, 1, 1), [(1, "turf", [0, 0, 0], [1, 1, 1])]), "plant"
        )
        self.assertEqual(target_class((0, 0, 0), []), "floor")

    def test_surface_pair_at_handoff_is_not_final_score(self):
        from detail_report import survey

        lines = [
            "ROOM_SKIP 11.0 settle timeout 1",
            "ROOM_PICTURE 12.0 1 1 rest",
            "ROOM_V1 245 10 4 2 0.40 0.32 3",
            "ROOM_CLOSE 13.0 20 8 100",
            "ROOM_V1 310 30 8 4 0.91 0.80 9",
            "ROOM_SKIP 17.0 proof 2",
        ]
        row = survey(lines)
        self.assertEqual(row["handoff"], 0.40)
        self.assertEqual(row["recovered"], [1])
        self.assertEqual(row["skips"], {"settle timeout": 1})
        self.assertIsNone(survey(lines[:3])["handoff"])

    def test_home_two_shell_needs_translated_views(self):
        from surface_probe import project, walls

        views = list(walls())
        self.assertEqual(project(views[:2])[1], 0)
        self.assertGreater(project(views[:4])[1], 0)
        self.assertGreater(project(views)[1], project(views[4:])[1])
        self.assertEqual(project(views), project(views[4:] + views[:4]))

    def test_bad_handoff_on_one_home_fails_even_with_a_high_final_mean(self):
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from pathlib import Path

        from detail_report import compare_pairs

        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            for n in range(1, 9):
                for version in ("surface", "finish"):
                    current = root / version / "all" / f"homes-{n}"
                    current.mkdir(parents=True)
                    scope = {"surface": {"score": 0.90}, "close": {"score": 0.88}}
                    result = {
                        "reachable": {"room": scope},
                        "landed": True,
                        "contact": False,
                        "truncated": False,
                    }
                    (current / "outcome.json").write_text(json.dumps(result))
                    prefix = "ROOM_V1 100 0 0 0 0.90 0.85 10\n"
                    if version == "finish":
                        prefix += "ROOM_CLOSE 5.1 12 2 10\n"
                    (current / "worker.log").write_text(prefix)
            compare_pairs(root)
            path = root / "finish/all/homes-2/worker.log"
            path.write_text(
                path.read_text().replace("0.90", "0.45")
                + "ROOM_V1 110 0 0 0 0.90 0.85 10\n"
            )
            with self.assertRaisesRegex(SystemExit, "2, 'handoff'"):
                compare_pairs(root)
