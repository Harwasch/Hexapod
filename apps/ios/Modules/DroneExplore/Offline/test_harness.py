"""Exercise the disposable judge without invoking Swift."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import flight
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

    def test_staging_without_compilation(self):

        # Harness imports change cwd and install top-level modules with
        # overlapping names. Isolate each revision just like the launcher.
        for ref in [flight.HARNESS, flight.LEGACY]:
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as folder:
                subprocess.run(
                    [sys.executable, "-B", str(Path(__file__).resolve()), folder, ref],
                    cwd=Path(__file__).resolve().parent,
                    check=True,
                )


if __name__ == "__main__":
    root = Path(sys.argv[1])
    flight.unpack(root / "harness", sys.argv[2])
    flight.enter(root / "harness")
    import batch
    import compare

    import corridor

    assert "all" in batch.ceilings.ARMS
    corridor.install(compare, compare.revision("b0046a143"))
    work = root / "work"
    flight.stage(work, compare.revision("f302b3e0a"), compare)
    files = work / "Sources"
    compare.sources(files, "DroneKit", compare.revision("de17454c9"))
    compare.aircraft(files)
    compare.sources(files, "DroneTrack", compare.revision("723170cf7"))
    compare.sources(files, "DroneExplore", compare.revision("HEAD"))
    compare.wire(files, compare.revision("829b2b1cb"))
    entry = (files / "Compare/Loss.swift").read_text()
    assert "let area = Area(site.lot)" not in entry
    assert entry.count("sharp.reportFeed()") == entry.count("sharp.sample(") == 1
    if sys.argv[2] == flight.HARNESS:
        assert "blur: blur" in entry and "score-motion.json" in entry
        assert entry.count("private func equip(") == 1
