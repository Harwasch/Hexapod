"""restore_check.py picks the newest copy (the rest needs a bucket and PostGIS)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import restore_check  # noqa: E402


class NewestTests(unittest.TestCase):
    def test_newest_dump_by_key_and_never_a_manifest(self) -> None:
        listing = [
            {"Key": "operations/backups/daily/2026/12/worldops-20261231T030000Z.dump"},
            {"Key": "operations/backups/daily/2027/01/worldops-20270101T030000Z.dump.json"},
            {"Key": "operations/backups/daily/2027/01/worldops-20270101T030000Z.dump"},
            {"Key": "operations/backups/daily/2026/12/worldops-20261230T030000Z.dump"},
        ]
        self.assertEqual(
            restore_check.newest(listing), "operations/backups/daily/2027/01/worldops-20270101T030000Z.dump"
        )

    def test_an_empty_bucket_fails_loudly(self) -> None:
        with self.assertRaises(SystemExit):
            restore_check.newest([])


if __name__ == "__main__":
    unittest.main()
