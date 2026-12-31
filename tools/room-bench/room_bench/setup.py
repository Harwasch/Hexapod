"""One-shot room setup for the host runner."""

import gc
import pickle
import sys
from pathlib import Path
from typing import cast

from .inputs import Route, prepare
from .model import load_glb
from .runner import RUN_ERRORS, baseline


def setup(room: Path, dest: Path, route: Route, flags: list[str]) -> None:
    job = prepare(room, dest, route, without_drafts="--without-drafts" in flags)
    if "--guided" in flags and not any((job.training / "drafts").glob("*.glb")):
        raise ValueError("--guided requires drafts in the prepared job's /training/drafts")
    # Release cyclic trimesh objects between independent loads of the scan.
    gc.collect()
    backup = baseline((job.training / "scan.glb").read_bytes())
    gc.collect()
    load_glb(backup, final=True).geometry()
    (dest / "fallback.glb").write_bytes(backup)


if __name__ == "__main__":
    _, source, folder, route, *flags = sys.argv
    dest = Path(folder)
    try:
        setup(Path(source), dest, cast(Route, route), flags)
    except Exception as exc:  # noqa: BLE001 - report unexpected decoder failures to the parent too.
        error = (
            exc
            if isinstance(exc, RUN_ERRORS)
            else RuntimeError(f"room setup failed: {type(exc).__name__}: {exc}")
        )
        (dest.parent / "setup.error").write_bytes(pickle.dumps(error))
        raise SystemExit(1) from None
