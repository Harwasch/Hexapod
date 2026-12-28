"""Image definition for worldops-machine:v1. Requires the joined checkout's kit."""

from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def machine_image() -> Any:
    import modal

    return (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install("blender", "curl", "git", "npm", "util-linux", "ca-certificates")
        .run_commands(
            "curl -fsSL https://claude.ai/install.sh -o /tmp/install.sh"
            " && bash /tmp/install.sh && install -m 755 ~/.local/bin/claude /usr/local/bin/claude",
            "npm install --prefix /opt/term --ignore-scripts --no-audit --no-fund"
            " @xterm/xterm@5.5.0 @xterm/addon-fit@0.10.0",
            "useradd -M -d /dev/shm/home -s /bin/bash person && install -d -m 1777 /work",
        )
        .add_local_dir(
            HERE.parent / "agent-kit",
            "/opt/kit",
            copy=True,
            ignore=["**/.*", "**/__pycache__", "**/*.pyc", "tests"],
        )
        .pip_install("/opt/kit", "aiohttp==3.14.5")
        .add_local_dir(
            HERE / "machine",
            "/opt/machine",
            copy=True,
            ignore=["**/__pycache__", "**/*.pyc"],
        )
        .run_commands(
            "ln -s /opt/machine /usr/local/lib/python3.12/site-packages/machine",
            "command -v worldops && command -v blender && test -x /usr/local/bin/claude",
        )
    )


if __name__ == "__main__":
    import modal

    # docs/agent-customers.md "Putting it live". The API starts machines from this name.
    app = modal.App.lookup("worldops-machines", create_if_missing=True)
    machine_image().build(app).publish("worldops-machine:v1")
