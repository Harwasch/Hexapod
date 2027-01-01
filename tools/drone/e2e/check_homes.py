"""Run the joined simulator tests on Linux without launching any flights."""

import os
import tempfile
from pathlib import Path

import batch
import compare
import wall_mode


def check(work):
    compare.prepare(work)
    compare.sources(work / "Sources", "DroneSimulated", wall_mode.SIMULATOR)
    pilot = compare.build(
        work,
        compare.revision("165ab6ec4"),
        compare.revision("f66b93ba7"),
        work,
        compare.revision("1d917cd54"),
        ground=compare.revision("829b2b1cb"),
        tests=True,
    )
    print((work / "build.log").read_text())
    batch.check_frames(work, pilot)


if __name__ == "__main__":
    os.chdir(compare.HERE.parents[2])
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
