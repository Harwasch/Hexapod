import unittest

from check_gate import evaluate


def ticks():
    for i in range(2400):
        forward = 0 if i < 1200 else (1 if i // 100 % 2 == 0 else -1) * 0.2 / 3
        yield {
            "i": i + 67, "flight": "flying", "phase": "hover" if i < 1200 else "explore",
            "sticks": dict(right=0, up=0, forward=forward, turn=0),
            "landing": False, "action": "none", "lock": True, "reason": "explorer",
        }


class GateTests(unittest.TestCase):
    def test_float32_sticks(self):
        rows = list(ticks())
        rows[1200]["sticks"]["forward"] = 0.06666667014360428
        self.assertTrue(evaluate(rows)["pass"])
        rows[1200]["sticks"]["forward"] = 0.067
        self.assertFalse(evaluate(rows)["pass"])

    def test_stale_flag_is_separate_from_land(self):
        rows = list(ticks())
        for row in rows[100:105]:
            row.update(reason="stale", landing=True)
        rows[100]["heightError"] = 0.205
        result = evaluate(rows)
        self.assertEqual(result["landing_flags"], 5)
        self.assertEqual(result["actions"], {"none": 2400})
        self.assertEqual(result["starts_over_20cm"], 1)

    def test_each_block_has_one_primary_reason_and_all_concurrent_vetoes(self):
        rows = list(ticks())
        rows[50].update(reason="blocked", causes=["visual brake"])
        rows[1200].update(reason="blocked", causes=["height mismatch", "FC direction"],
                          heightError=0.19, bound=0.09)
        rows[1201].update(reason="blocked", causes=["visual direction", "FC direction"])
        rows[1202].update(reason="blocked")
        result = evaluate(rows)["blocks"]
        self.assertEqual(result["hover"]["first"], {"visual brake": 1})
        self.assertEqual(result["legs"]["first"],
                         {"height mismatch": 1, "visual direction": 1, "unclassified": 1})
        self.assertEqual(result["legs"]["all"]["FC direction"], 2)
        self.assertAlmostEqual(result["legs"]["median_height_limit_m"], 0.16)
        self.assertEqual(result["legs"]["median_height_error_m"], 0.19)

    def test_partial_or_false_pass(self):
        rows = list(ticks())
        for prefix in ([], rows[:1200], rows[:-1], rows[:200] + rows[201:] + [rows[-1]]):
            self.assertFalse(evaluate(prefix)["pass"])
        for field, value in (("landing", True), ("flight", "landing"), ("action", "land")):
            one = list(ticks())
            one[400][field] = value
            self.assertFalse(evaluate(one)["pass"])
        for i, axis, speed in [(0, "turn", 0.2), (1550, "forward", 0.05)]:
            one = list(ticks())
            one[i]["sticks"][axis] = speed
            self.assertFalse(evaluate(one)["pass"])
        for tick in rows[1200:1300]:
            tick["sticks"]["forward"] = 0
        self.assertFalse(evaluate(rows)["pass"])
