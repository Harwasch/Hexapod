import json
import unittest

from linked_batch import activity


class ActivityTests(unittest.TestCase):
    def test_completed_per_flying_minute(self):
        ticks = [
            dict(flight="grounded"),
            dict(flight="flying", phase="hover", viewpoints=0),
            dict(flight="flying", phase="explore", viewpoints=1, settlingSeconds=0.05),
            dict(flight="flying", phase="hover", padWaitReason="shaft"),
            dict(flight="flying", phase="turn", returnReason="search", routeIssue="bend"),
            dict(flight="landing", viewpoints=4),
        ]
        self.assertEqual(
            activity(map(json.dumps, ticks)),
            ["1", "300.00", "0.05", "2", "search", "shaft", "bend"],
        )

    def test_missing_metrics_are_not_zero(self):
        self.assertEqual(activity([])[:3], ["—"] * 3)
