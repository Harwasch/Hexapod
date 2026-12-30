"""Standalone CPU-only spatial AlexNet LPIPS. Image paths and unseen grids on stdin."""

import contextlib
import hashlib
import io
import json
import sys
from pathlib import Path

import lpips
import numpy as np
import torch
from PIL import Image
from scipy.ndimage import maximum_filter  # type: ignore[import-untyped]


def tensor(rgb: np.ndarray) -> torch.Tensor:
    return torch.from_numpy(rgb).permute(2, 0, 1)[None].float() / 127.5 - 1


def main() -> None:
    torch.set_num_threads(2)
    weights = Path(torch.hub.get_dir()) / "checkpoints/alexnet-owt-7be5be79.pth"
    if not weights.is_file():
        raise SystemExit("Cache AlexNet weights before running offline")
    with contextlib.redirect_stdout(sys.stderr):
        model = lpips.LPIPS(net="alex", spatial=True, pretrained=False).eval()
        # Torch rejects legacy weights-only files. Only load the pinned LPIPS
        # package checkpoint this way, never data supplied by a benchmark.
        data = (Path(lpips.__file__).parent / "weights/v0.1/alex.pth").read_bytes()
        if (
            hashlib.sha256(data).hexdigest()
            != "df73285e35b22355a2df87cdb6b70b343713b667eddbda73e1977e0c860835c0"
        ):
            raise ValueError("Expected packaged LPIPS v0.1 alex weights")
        model.load_state_dict(
            torch.load(io.BytesIO(data), map_location="cpu", weights_only=False), strict=False
        )
    results = []
    with torch.inference_mode():
        for *triple, grid in json.load(sys.stdin):
            truth, picture, stale = [np.array(Image.open(p).convert("RGB")) for p in triple]
            spatial = model(tensor(truth), tensor(picture))[0, 0].numpy()
            mask = maximum_filter(np.any(truth != stale, axis=2), size=25)
            unseen = None
            if grid is not None:
                region = np.asarray(grid, dtype=bool).repeat(8, axis=0).repeat(8, axis=1)
                unseen = float(spatial[region].mean())
            results.append(
                {
                    "lpips_unseen": unseen,
                    "lpips": float(spatial.mean()),
                    "lpips_changed": float(spatial[mask].mean()) if mask.any() else None,
                }
            )
    json.dump(results, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
