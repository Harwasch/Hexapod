"""Only requests marked TEST are ever opened."""

import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "request_video_check", Path(__file__).resolve().parents[1] / "request_video_check.py"
)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


class Tests(unittest.TestCase):
    def test_a_visitors_video_is_never_opened(self):
        rows = [
            {"name": "Contest Hall", "videoUrl": "https://a"},
            {"name": "TEST video check", "videoUrl": None},
            {"name": "TEST video check", "videoUrl": "https://b"},
        ]
        self.assertEqual([r["videoUrl"] for r in check.tests(rows)], ["https://b"])


if __name__ == "__main__":
    unittest.main()
