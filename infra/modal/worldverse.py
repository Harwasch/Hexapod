"""Private, one-picture WorldVerse worker. See docs/WORLDVERSE.md before running."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import modal

NAME = os.getenv("WORLDVERSE_APP", "worldops-draw-worldverse")
COMMIT = "9cad57fe7b50224dd3bb84f38dc39879d438449b"
SOURCE_SHA256 = "b317b4caaf789c4489062a50873fbe103c75e7efddea22d6048890d0dbcd8e0c"
RELEASES = {
    "ar": ("Yuppie1204/WorldVerse-AR", "706672f6e8392e015944ab6d7c3cac0cd4b240dc"),
    "bidirectional": ("Yuppie1204/WorldVerse", "002f4b009ca345f7cd5fa907469f493af38ef7ec"),
}
MODE = "ar"
REPO, REVISION = RELEASES[MODE]
VERSION = f"worldverse-{MODE}/{REVISION}/{COMMIT}/bf16-sdpa-wan"
LIGHTVAE_REVISION = ""  # Required for Lite, unavailable offline. Use the bundled Wan2.1 VAE.
CHECKPOINT = Path("/weights") / REVISION
INBOX = Path("/inbox")
app = modal.App(NAME)
volume = modal.Volume.from_name(f"{NAME}-weights", create_if_missing=True)
inbox = modal.Volume.from_name(f"{NAME}-inbox", create_if_missing=True, version=2)


def check_source(root: Path) -> None:
    """Pin the contents as well as the commit, including any untracked Python."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    if digest.hexdigest() != SOURCE_SHA256:
        raise RuntimeError(f"Expected clean WorldVerse sources at {COMMIT}")


# Mount only the reviewed package, under a distinct name from this Modal module.
source = Path.home() / ".cache/draw-view/worldverse"
if modal.is_local() and source.is_dir():
    check_source(source / "worldverse")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("setuptools==80.9.0", "wheel==0.45.1", "packaging==25.0")
    .pip_install_from_requirements(
        str(Path(__file__).with_name("worldverse-requirements.txt")),
        extra_options="--no-build-isolation --no-deps",
    )
    .run_commands("python -m pip check")
    .env({"WORLDVERSE_APP": NAME, "HF_HUB_DISABLE_TELEMETRY": "1"})
    .add_local_dir(
        source / "worldverse", "/opt/wv/wv_runtime", ignore=lambda p: p.suffix != ".py", copy=True
    )
    .add_local_file(source / "LICENSE", "/opt/wv/LICENSE", copy=True)
    .add_local_file(source / "NOTICE", "/opt/wv/NOTICE", copy=True)
)
if not modal.is_local():
    check_source(Path("/opt/wv/wv_runtime"))
    sys.path.insert(0, "/opt/wv")


def verify_file(path: Path, item: Any) -> None:
    """Hub LFS SHA-256 or the Git blob ID for ordinary config/tokenizer files."""
    if path.stat().st_size != item.size:
        raise ValueError(f"Wrong size for {path.name}")
    with path.open("rb") as stream:
        if item.lfs:
            valid = hashlib.file_digest(stream, "sha256").hexdigest() == item.lfs.sha256
        else:
            blob = hashlib.sha1(f"blob {item.size}\0".encode(), usedforsecurity=False)
            valid = hashlib.file_digest(stream, lambda: blob).hexdigest() == item.blob_id
    if not valid:
        raise ValueError(f"Wrong digest for {path.name}")


@app.function(
    image=image,
    volumes={"/weights": volume},
    cpu=4,
    memory=16384,
    max_containers=1,
    timeout=3600,
    scaledown_window=10,
)
def fill() -> str:
    from huggingface_hub import HfApi, hf_hub_download
    from wv_runtime import inspect_checkpoint

    info = HfApi(token=False).model_info(REPO, revision=REVISION, files_metadata=True)
    if info.sha != REVISION or not info.siblings:
        raise ValueError("Unverified model revision")
    # A failed re-fill must not leave a previous success marker on changed files.
    marker = CHECKPOINT / "verified"
    marker.unlink(missing_ok=True)
    for item in info.siblings:
        name = item.rfilename
        if Path(name).suffix not in {
            ".json",
            ".safetensors",
            ".pth",
            ".pt",
            ".bin",
            ".model",
            ".txt",
        }:
            continue
        path = hf_hub_download(REPO, name, revision=REVISION, token=False, local_dir=CHECKPOINT)
        verify_file(Path(path), item)
    inspect_checkpoint(CHECKPOINT, {"mode": MODE})
    marker.write_text(REVISION)
    volume.commit()
    return VERSION


def load_pipeline() -> Any:
    import torch
    from wv_runtime import WorldVersePipeline
    from wv_runtime.utils.inference_options import configure_inference

    if (CHECKPOINT / "verified").read_text() != REVISION:
        raise RuntimeError("Run fill for this release first")
    device = torch.device("cuda")
    options = {
        "resident_models": True,
        "condition_cache": True,
        "kv_cache": True,
        "fused_norm_rope": False,
        "fused_sp_qkv": False,
        "fp8_dit": False,
        "lightvae_lite": False,
    }
    if options["lightvae_lite"] and not LIGHTVAE_REVISION:
        raise RuntimeError("Missing required LightVAE Lite revision")
    pipe = WorldVersePipeline.from_pretrained(
        CHECKPOINT, mode=MODE, device=device, torch_dtype=torch.bfloat16, attn_backend="sdpa"
    )
    configure_inference(pipe, options, device)
    return pipe


def predict(pipe: Any, source: Path) -> bytes:
    from wv_runtime.data import load_scene_inputs, scene_to_pipeline_kwargs
    from wv_runtime.utils.io import save_pngs

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "reference").mkdir()
        for path in source.rglob("*"):
            name = path.relative_to(source).as_posix()
            if path.is_symlink():
                raise ValueError("Unexpected input file")
            if name == "reference" and path.is_dir():
                continue
            if name not in {
                "meta.json",
                "cameras.npz",
                "rendering.npy",
                "mask.npy",
            } and not re.fullmatch(r"reference/[0-9]{3}\.png", name):
                raise ValueError("Unexpected input file")
            shutil.copyfile(path, root / name)
        scene = load_scene_inputs(root, width=1280, height=720)
        kwargs = scene_to_pipeline_kwargs(scene, device=pipe.device, dtype=pipe.torch_dtype)
        # Upstream defaults select 4/1 or 35/5 from the checkpoint. One joint AR chunk.
        if MODE == "ar":
            kwargs["ar_first_chunk_size"] = kwargs.pop("num_frames")
        frames = pipe(**kwargs)
        if frames.shape[1] != len(scene.target_poses):
            raise ValueError("Incomplete trajectory")
        (png,) = save_pngs(frames[0, -1:], root)
        return png.read_bytes()


@app.cls(
    image=image.env({"HF_HUB_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false"}),
    volumes={"/weights": volume.with_mount_options(read_only=True), "/inbox": inbox},
    block_network=True,
    restrict_modal_access=True,
    gpu="H200",
    cpu=4,
    memory=65536,
    min_containers=0,
    max_containers=1,
    scaledown_window=10,
    timeout=420,
)
class WorldVerse:
    pipe: Any = None

    @modal.method()
    def draw(self, folder: str) -> tuple[float, str]:
        # Lazy initialization puts the first weight load inside the metered hard timeout.
        start = time.monotonic()
        if not re.fullmatch(r"[0-9a-f]{32}", folder):
            raise ValueError("Invalid inbox folder")
        try:
            connection = socket.create_connection(("1.1.1.1", 443), timeout=1)
        except OSError:
            pass
        else:
            connection.close()
            raise RuntimeError("Outbound network is open")

        inbox.reload()
        source = INBOX / folder
        if source.is_symlink():
            raise ValueError("Invalid inbox folder")
        import torch

        if self.pipe is None:
            self.pipe = load_pipeline()
        with torch.inference_mode():
            png = predict(self.pipe, source)
        torch.cuda.synchronize()
        (source / "picture.png").write_bytes(png)
        inbox.commit()
        return time.monotonic() - start, VERSION
