"""Keep login state on a separate filesystem from the only tree we save."""

import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import IO

WORK = Path("/work")
HOME = Path("/dev/shm/home")
PATH = "/usr/local/bin:/usr/bin:/bin"
MAX_BYTES = 200 * 1024 * 1024


def prepare_home(uid: int, gid: int) -> None:
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    if (
        not any(line.split()[4] == str(HOME.parent) and " - tmpfs " in line for line in mounts)
        or HOME.parent.stat().st_dev == WORK.stat().st_dev
    ):
        raise RuntimeError("A separate tmpfs is required")
    # Refuse to reuse an existing login, even after a failed launch.
    HOME.mkdir(mode=0o700)
    os.chown(HOME, uid, gid)


def shell_environment(kit: Mapping[str, str]) -> dict[str, str]:
    return {
        "HOME": str(HOME),
        "CLAUDE_CONFIG_DIR": str(HOME / ".claude"),
        "USER": "person",
        "SHELL": "/bin/bash",
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "PATH": PATH,
        "WORLDOPS_PLACE_KEY": kit["WORLDOPS_PLACE_KEY"],
        "WORLDOPS_URL": kit["WORLDOPS_URL"],
    }


def ordinary(name: str) -> bool:
    lower = name.lower()
    return (
        not lower.startswith(".")
        and "keychain" not in lower
        and lower not in {"credentials", "credentials.json", "keyrings", "login.keyring"}
    )


def stage(work: Path, target: Path) -> None:
    # The shell can edit /work during a save. Pin each directory and open each file
    # without following links. Only the supervisor can change the staged copy.
    device = work.stat().st_dev
    for root, dirs, files, fd in os.fwalk(work):
        dirs[:] = [name for name in dirs if ordinary(name)]
        destination = target / Path(root).relative_to(work)
        destination.mkdir(exist_ok=True)
        for name in files:
            if not ordinary(name):
                continue
            try:
                descriptor = os.open(name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=fd)
            except OSError:
                continue
            with os.fdopen(descriptor, "rb") as source:
                info = os.fstat(descriptor)
                if stat.S_ISREG(info.st_mode) and info.st_dev == device and info.st_nlink == 1:
                    with (destination / name).open("xb") as output:
                        shutil.copyfileobj(source, output)


def save(kit: Mapping[str, str], work: Path = WORK) -> bool:
    # /work is sticky and owned by root. The unprivileged shell can't replace
    # this private directory or smuggle its shell environment into worldops.
    try:
        with tempfile.TemporaryDirectory(dir=work, prefix=".save-") as directory:
            stage(work, Path(directory))
            result = subprocess.run(
                ["/usr/local/bin/worldops", "save"],
                cwd=directory,
                env={
                    "PATH": PATH,
                    "WORLDOPS_URL": kit["WORLDOPS_URL"],
                    "WORLDOPS_PLACE_KEY": kit["WORLDOPS_PLACE_KEY"],
                    "PYTHONSAFEPATH": "1",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=45,
                check=False,
            )
            return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def restore(archive: IO[bytes], work: Path = WORK) -> None:
    """Extract into a fresh directory before starting the terminal. Never restore links."""
    remaining = MAX_BYTES

    def copy(name: str, size: int, source: IO[bytes]) -> None:
        nonlocal remaining
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or size > remaining:
            raise ValueError("Invalid work archive")
        if not all(ordinary(part) for part in path.parts):
            return
        remaining -= size
        destination = work / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output:
            shutil.copyfileobj(source, output)

    is_zip = zipfile.is_zipfile(archive)
    archive.seek(0)
    if is_zip:
        with zipfile.ZipFile(archive) as saved:
            for item in saved.infolist():
                if not item.is_dir() and not stat.S_ISLNK(item.external_attr >> 16):
                    with saved.open(item) as member:
                        copy(item.filename, item.file_size, member)
    else:
        with tarfile.open(fileobj=archive, mode="r:*") as tar:
            for entry in tar:
                if entry.isfile():
                    stream = tar.extractfile(entry)
                    if stream is None:
                        raise ValueError("Missing work file")
                    with stream:
                        copy(entry.name, entry.size, stream)
