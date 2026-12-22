"""Opt-in L4 refinement. Credentials and scene version writes stay on the room worker."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
SHARED = HERE / "app.py" if modal.is_local() else Path("/root/preview_training_app.py")
spec = importlib.util.spec_from_file_location("preview_training", SHARED)
assert spec is not None and spec.loader is not None
shared = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = shared
spec.loader.exec_module(shared)

app = modal.App("hexapod-live-preview")
image = shared.image.add_local_file(SHARED, "/root/preview_training_app.py").add_local_file(
    HERE / "live_preview_train.py", "/root/live_preview_train.py"
)


# max_containers=1: one L4 at most. scaledown_window is the billed idle after each call;
# tools/live/buildup/budget.py meters the daily budget with the same value (SCALEDOWN_S).
@app.function(
    image=image,
    gpu="L4",
    cpu=2,
    memory=8192,
    max_containers=1,
    timeout=120,
    retries=0,
    scaledown_window=30,
)
def refine(payload: bytes) -> bytes:
    return invoke_trainer(payload)


def invoke_trainer(payload: bytes) -> bytes:
    # The production image has separate pipeline and CUDA Python interpreters.
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "seed.npz"
        output = Path(scratch) / "result.npz"
        source.write_bytes(payload)
        subprocess.run(
            [shared.TRAINER_PYTHON, "/root/live_preview_train.py", source, output],
            check=True,
            timeout=100,
        )
        return output.read_bytes()
