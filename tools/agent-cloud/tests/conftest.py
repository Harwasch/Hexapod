"""Keep SDK discovery away from the developer's profiles."""

import os
import runpy
import sys
from pathlib import Path

os.environ["MODAL_CONFIG_PATH"] = os.devnull
os.environ["XDG_CONFIG_HOME"] = os.devnull

# Mock transports stand in for both SDKs and the API.
guard = Path(__file__).resolve().parents[3] / "scripts/test_loopback/sitecustomize.py"
sys.addaudithook(runpy.run_path(str(guard))["loopback"])
