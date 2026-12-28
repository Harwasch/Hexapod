import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

KIT = Path(__file__).resolve().parents[1]


def test_wheel_help() -> None:
    # Install only the local artifact. Help must work without a renderer or network.
    with TemporaryDirectory() as scratch:
        root = Path(scratch)
        env = {**os.environ, "UV_OFFLINE": "1", "UV_LINK_MODE": "hardlink"}
        env.pop("PYTHONPATH", None)

        def run(*args: str | Path) -> str:
            return subprocess.check_output(args, cwd=root, env=env, text=True)

        run("uv", "build", "--wheel", "--out-dir", root, KIT)
        (wheel,) = root.glob("*.whl")
        run("uv", "venv", "--python", sys.executable, "venv")
        scripts = root / "venv" / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        run(
            "uv",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--python",
            scripts / f"python{suffix}",
            wheel,
        )
        help_text = run(scripts / f"worldops{suffix}", "--help")
        assert "worldops" in help_text and "--replace" in help_text
        with ZipFile(wheel) as archive:
            assert {"worldops/AGENTS.md", "worldops/CLAUDE.md"} <= set(archive.namelist())


def test_no_registry_install_in_docs() -> None:
    repo = KIT.parents[1]
    paths = [
        repo / "README.md",
        repo / "AGENTS.md",
        *(repo / "docs").rglob("*.md"),
        *KIT.glob("*.md"),
    ]
    for path in paths:
        if path.exists():
            assert not re.search(
                r"\bpip3?\s+install\s+worldops\b", path.read_text(encoding="utf-8"), re.IGNORECASE
            ), path
