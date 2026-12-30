"""Run the compiled test target against a fresh loopback aircraft per case, inside jail."""

import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
TEST = "/repo/.swift-scratch/DroneKit/debug/DroneKitPackageTests.xctest"
CASES = {
    "clean": [],
    "loss": ["--seed", "937", "--loss", "0.08", "--delay", "0.035", "--reorder", "0.25"],
    "stall": ["--ignore-land"],
    "battery": ["--low-battery"],
}


def check(name):
    print(f"Simulated flight ({name})", flush=True)
    with subprocess.Popen(
        [sys.executable, str(HERE / "aircraft.py"), *CASES[name]],
        stdout=subprocess.PIPE, text=True,
    ) as aircraft:
        try:
            if aircraft.stdout.readline().strip() != "Simulated Neo 2 ready":
                raise RuntimeError("Loopback setup failed")
            result = subprocess.run(
                [TEST, "--testing-library", "swift-testing", "--no-parallel",
                 "--filter", "isolatedNeoFlight"],
                env=dict(os.environ, NEO2_LOOPBACK=name),
                timeout=35,
            )
            result.check_returncode()
        finally:
            aircraft.terminate()
            report = aircraft.communicate(timeout=3)[0]
            print(report, flush=True)
        if "Simulated touchdown" not in report:
            raise RuntimeError("Missing independent touchdown observation")
        if name == "loss" and ("lost 0," in report or "reordered 0" in report):
            raise RuntimeError("Faults did not occur")


for scenario in sys.argv[1:] or CASES:
    check(scenario)
