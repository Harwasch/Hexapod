"""Run the compiled test target against a fresh loopback aircraft per case, inside jail."""

import os
from pathlib import Path
import signal
import subprocess
import time
import sys

HERE = Path(__file__).resolve().parent
TEST = "/repo/.swift-scratch/DroneKit/debug/DroneKitPackageTests.xctest"
CASES = {
    "clean": [],
    "loss": ["--seed", "937", "--loss", "0.08", "--delay", "0.035", "--reorder", "0.25"],
    "stall": ["--ignore-land"],
    "battery": ["--low-battery"],
    "confirm": ["--confirm"],
    "protected": ["--protected"],
    "reconnect": ["--drop"],
    "frozen": ["--frozen"],
    "ground": ["--false-ground"],
    "suspend": ["--suspend"],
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
            cmd = [TEST, "--testing-library", "swift-testing", "--no-parallel",
                   "--filter", "isolatedNeoFlight"]
            with subprocess.Popen(cmd, env=dict(os.environ, NEO2_LOOPBACK=name)) as client:
                try:
                    if name == "suspend":
                        deadline = time.monotonic() + 20
                        while time.monotonic() < deadline:
                            pid, status = os.waitpid(client.pid, os.WUNTRACED | os.WNOHANG)
                            if pid:
                                if not os.WIFSTOPPED(status):
                                    client.returncode = os.waitstatus_to_exitcode(status)
                                    raise RuntimeError("Client exited before suspension")
                                time.sleep(3.5)
                                client.send_signal(signal.SIGCONT)
                                break
                            time.sleep(0.02)
                        else:
                            raise RuntimeError("Missing suspension")
                    if client.wait(timeout=35) != 0:
                        raise RuntimeError("Client failed")
                finally:
                    if client.poll() is None:
                        client.kill()
            if aircraft.wait(timeout=5) != 0:
                raise RuntimeError("Simulated aircraft failed")
        finally:
            if aircraft.poll() is None:
                aircraft.terminate()
            report = aircraft.communicate(timeout=3)[0]
            print(report, flush=True)
        markers = {
            "stall": ["Override 0x1F"],
            "confirm": ["Protected hover", "Confirmed 0x1E"],
            "protected": ["Protected hover", "Override 0x1F"],
            "reconnect": ["Radio silent", "Residual motion", "Rejoined"],
            "frozen": ["Gauge frozen"],
            "ground": ["False ground"],
            "suspend": ["Residual motion", "Still airborne without watchdog", "Rejoined"],
        }
        if any(marker not in report for marker in markers.get(name, [])):
            raise RuntimeError("Missing fault evidence")
        if name not in ("stall", "protected") and "Override" in report:
            raise RuntimeError("Unexpected protection override")
        if "Ground session closed" not in report:
            raise RuntimeError("Missing grounded disconnect")
        if "Simulated touchdown" not in report:
            raise RuntimeError("Missing independent touchdown observation")
        if name == "loss" and ("lost 0," in report or "reordered 0" in report):
            raise RuntimeError("Faults did not occur")


for scenario in sys.argv[1:] or CASES:
    check(scenario)
