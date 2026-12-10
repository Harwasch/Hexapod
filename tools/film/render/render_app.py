"""Modal app: Blender 4.2.3 + Cycles OptiX on one GPU per frame, writing to the hex-film volume.

Launched only through cli.py, which plans the frames, gates the budget and picks the GPU and
timeout per launch (`Function.with_options`). Never deployed: the app lives while cli.py runs
(frames runs detach, so a dropped laptop link does not cancel a long render).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import modal

APP_NAME = "hex-film-render"
VOLUME_NAME = "hex-film-render"
VOL = Path("/vol")
CPU = 4.0
MEM_MIB = 16384
BLENDER = "blender-4.2.3-linux-x64"
BLENDER_SHA256 = "3a64efd1982465395abab4259b4091d5c8c56054c7267e9633e4f702a71ea3f4"
# download.blender.org challenges scripted clients; these official mirrors serve the same file.
MIRRORS = [
    "https://mirrors.ocf.berkeley.edu/blender/release/Blender4.2",
    "https://ftp.nluug.nl/pub/graphics/blender/release/Blender4.2",
    "https://mirror.clarkson.edu/blender/release/Blender4.2",
]
HERE = Path(__file__).resolve().parent
_STARTED = time.monotonic()

_fetch = " || ".join(
    f"curl -fsSL --retry 3 -o /tmp/b.tar.xz {m}/{BLENDER}.tar.xz" for m in MIRRORS
)
image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(
        "curl",
        "xz-utils",
        "libx11-6",
        "libxi6",
        "libxxf86vm1",
        "libxfixes3",
        "libxrender1",
        "libxkbcommon0",
        "libsm6",
        "libice6",
        "libgl1",
        "libegl1",
        "libglu1-mesa",
        "libwayland-client0",
    )
    .run_commands(
        f"({_fetch})",
        f"echo '{BLENDER_SHA256}  /tmp/b.tar.xz' | sha256sum -c -",
        "tar -xJf /tmp/b.tar.xz -C /opt && rm /tmp/b.tar.xz",
        f"/opt/{BLENDER}/blender -b --factory-startup --version",
    )
    .add_local_file(HERE / "settings.py", "/root/job/settings.py")
    .add_local_file(HERE / "blender_job.py", "/root/job/blender_job.py")
    .add_local_file(HERE / "smoke_scene.py", "/root/job/smoke_scene.py")
)
app = modal.App(APP_NAME)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True, version=2)


def _gpu_name() -> str:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


@app.function(
    image=image,
    gpu="L4",
    cpu=CPU,
    memory=MEM_MIB,
    timeout=1800,
    volumes={str(VOL): volume},
    max_containers=8,
    min_containers=0,
    scaledown_window=2,
    retries=0,
)
def render(task: dict) -> dict:
    """Render one frame. Skips it when its 8-bit PNG (the checkpoint, written last) exists."""
    t0 = time.monotonic()
    out8, out16 = VOL / task["out8"], VOL / task["out16"]
    volume.reload()
    if out8.exists() and not task.get("force"):
        return {"key": task["out8"], "skipped": True}
    if task.get("local_cache"):
        # The .blend's absolute and relative asset paths point into the local cache; mirror it.
        link = Path(task["local_cache"])
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists():
            link.symlink_to(VOL / "cache")
    scratch = Path("/tmp/out")
    shutil.rmtree(scratch, ignore_errors=True)
    job = {
        **{
            k: task[k]
            for k in ("crop", "frame", "samples", "device", "scene")
            if k in task
        },
        "out16": str(scratch / "16.png"),
        "out8": str(scratch / "8.png"),
    }
    cmd = [f"/opt/{BLENDER}/blender", "-b"]
    if task["scene"] == "blend":
        cmd += [str(VOL / task["blend"])]
    else:
        cmd += ["--factory-startup", "-P", "/root/job/smoke_scene.py"]
    cmd += [
        "-t",
        str(int(CPU)),
        "--python-exit-code",
        "1",
        "-P",
        "/root/job/blender_job.py",
        "--",
        json.dumps(job),
    ]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("HEXFILM_RESULT ")]
    if proc.returncode != 0 or not lines:
        tail = (proc.stdout + proc.stderr)[-3000:]
        raise RuntimeError(
            f"blender exited {proc.returncode} on {task['out8']}:\n{tail}"
        )
    result = json.loads(lines[-1].removeprefix("HEXFILM_RESULT "))
    # 16-bit master first, then the 8-bit PNG: its presence marks the frame done.
    for src, dst in ((scratch / "16.png", out16), (scratch / "8.png", out8)):
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    volume.commit()
    return {
        "key": task["out8"],
        "skipped": False,
        **result,
        "task_s": round(time.monotonic() - t0, 2),
        "container_age_s": round(time.monotonic() - _STARTED, 2),
        "gpu": _gpu_name(),
    }
