"""Physics regression. Run through compile in release mode. Save baseline outside the tree."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import assumptions
import compare
import truth
import wall_mode


def build(work):
    root = work / "Sources"
    replay = root / "Replay"
    replay.mkdir(parents=True)
    shutil.copy(compare.HERE / "benchmark/rescore/Package.swift", work)
    shutil.copy(compare.HERE / "benchmark/AirCheck.swift", replay)
    compare.sources(root, "DroneKit", compare.revision("1d917cd54"))
    compare.sources(root, "DroneSimulated", wall_mode.SIMULATOR)
    compare.aircraft(root)
    truth.install(root)
    subprocess.run(["swift", "build", "--package-path", work, "--disable-sandbox",
                    "--jobs", "3", "-c", "release", "-Xswiftc", "-enable-testing"], check=True)
    return work / ".build/release/Replay"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        binary = build(work)
        failures = []
        tests = [("steady", {"wind": speed}) for speed in (0, 0.06, 0.12, 0.45)]
        tests += [
            ("climb", {"wind": 0.45}),
            ("landing", {"wind": 0.45}),
            ("hold", {"wind": 0.45, "landing_residual": 0}),
            ("legacy", {"wind": 0.45, "legacy_air": 1}),
            ("delayed", {"wind": 0.45, "wind_after_hover": 1}),
            ("gust", {"wind": 0, "gusts": 1}),
        ]
        for test, options in tests:
            path = work / "inputs.json"
            path.write_text(json.dumps(options))
            env = dict(os.environ, AIR_CHECK=test, SORTIE_INPUTS=json.dumps(assumptions.settings(path)))
            run = subprocess.run([binary], env=env, stdout=subprocess.PIPE, timeout=20)
            print(test, options, run.returncode, run.stdout.splitlines()[-1:])
            if run.returncode:
                failures.append((test, options))
            if test == "gust":
                assert run.stdout == subprocess.check_output([binary], env=env, timeout=20)
            if options == {"wind": 0}:
                assert run.stdout == args.baseline.read_bytes(), "Still air changed"
        assert not failures, failures


if __name__ == "__main__":
    main()
