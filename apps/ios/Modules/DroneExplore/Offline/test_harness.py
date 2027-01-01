"""Exercise the disposable judge without invoking Swift."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import index


class Judges(unittest.TestCase):
    def test_single_direction_index_and_native_mask(self):
        for ref in ("b5b390a02", "1a3f8be62"):
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as folder:
                for name in ("LegalViews.swift", "ReachScore.swift"):
                    file = Path(folder) / name
                    path = f"{ref}:tools/drone/e2e/Sources/Sortie/{name}"
                    file.write_bytes(subprocess.check_output(["git", "show", path]))
                original = file.read_bytes()
                legal = file.with_name("LegalViews.swift")
                before = legal.read_bytes()
                index.index(legal)
                self.assertEqual(legal.read_text().count("class DirectionIndex"), 1)
                if ref == "1a3f8be62":
                    self.assertEqual(file.read_bytes(), original)
                    self.assertEqual(legal.read_bytes(), before)
