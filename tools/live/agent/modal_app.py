"""Image definition only. No GPU is provisioned by importing the runner."""

from pathlib import Path

import modal

from agent.evidence import Row

root = Path(__file__).resolve().parents[1]
app = modal.App("scene-modeling")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libegl1", "libegl-mesa0", "libgl1-mesa-dri")
    .pip_install(
        "numpy",
        "scipy",
        "opencv-python-headless",
        "pillow",
        "moderngl",
        "torch==2.10.0",
        "torchvision==0.25.0",
        "lpips==0.1.4",
        "aiohttp",
        "livekit",
        "livekit-api",
    )
    .run_commands("python -c 'import lpips; lpips.LPIPS(net=\"alex\")'")
    .add_local_python_source("agent", "buildup", "register")
    .add_local_file(root / "protocol.py", "/root/protocol.py")
    .add_local_file(root / "link.py", "/root/link.py")
    .add_local_dir(
        root.parent / "captures",
        "/captures",
        ignore=[
            "**/.venv/**",
            "**/__pycache__/**",
            "**/.mypy_cache/**",
            "**/.ruff_cache/**",
            "**/tests/**",
        ],
    )
)


@app.function(image=image, gpu="L4", timeout=90, retries=0, max_containers=1, scaledown_window=2)
def dispatch(operation: str, data: Row) -> Row:
    from agent.compute import dispatch as run

    return run(operation, data)
