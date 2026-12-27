"""Starting the API or the worker does not load the heavy analysis libraries.

Fly stops idle machines, so every first request after a quiet spell pays for the boot,
and importing scipy, pandas (through pyogrio and pvlib), rasterio and the rest cost
about a second of it. The routes and jobs that need them import them when they run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1]
HEAVY = ("scipy", "pandas", "rasterio", "rio_tiler", "pyogrio", "pvlib")


def loaded_after(module: str) -> list[str]:
    script = (
        f"import json, sys; import {module}; "
        f"print(json.dumps(sorted(m for m in {HEAVY!r} if m in sys.modules)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=API_DIR, capture_output=True, text=True, check=True
    )
    return list(json.loads(result.stdout.strip().splitlines()[-1]))


@pytest.mark.parametrize("module", ["app.main", "app.worker.loop"])
def test_starting_loads_no_heavy_analysis_library(module: str) -> None:
    assert loaded_after(module) == []
