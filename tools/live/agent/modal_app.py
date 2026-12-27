"""Image definition only. No GPU is provisioned by importing the runner."""

from pathlib import Path

import modal

from agent.evidence import Row

root = Path(__file__).resolve().parents[1]
app = modal.App("scene-modeling")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libegl1", "libegl-mesa0", "libgl1-mesa-dri", "libgl1", "libgl-dev", "libegl-dev")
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
)
for helper in ("splat_tiles", "splat_merge", "cell_grid", "view_cones"):
    image = image.add_local_file(
        root.parent / "captures" / f"{helper}.py", f"/captures/{helper}.py"
    )


@app.function(image=image, gpu="L4", timeout=90, retries=0, max_containers=1, scaledown_window=2)
def dispatch(operation: str, data: Row) -> Row:
    from agent.compute import dispatch as run

    return run(operation, data)


@app.function(image=image, gpu="L4", timeout=300, retries=0, max_containers=2, scaledown_window=2)
def judge_place(data: Row) -> Row:
    """A proposal from a customer's own agent, called by the API (services/model_judge.py)."""
    from agent.place_judge import judge

    return judge(data)
