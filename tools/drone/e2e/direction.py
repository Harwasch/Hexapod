"""Four paired arms. A single slot runs at most four serial aircraft on four cores."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from compare import HERE, build, prepare, revision, sources

OLD = "6e6f82271"
A = "cb98ff9ed"  # A reverted the transition at de548bc9e.
C = "codex/feat-drone-c"
G = "codex/feat-drone-g"


def binaries(root):
    refs = {
        key: revision(os.getenv("SORTIE_" + key, default))
        for key, default in (("OLD", OLD), ("A", A), ("C", C), ("G", G), ("F", "HEAD"))
    }
    print(refs, flush=True)
    (root / "refs.json").write_text(json.dumps(refs, indent=2))
    with tempfile.TemporaryDirectory(prefix="directions-") as temp:
        work = Path(temp)
        prepare(work)
        # Use the same profile and plant as the transition proof even after
        # upstream changes the installation dimensions and yaw model.
        sources(work / "Sources", "DroneSimulated", refs["OLD"])
        for arm in "abdc":
            print("Building", arm, flush=True)
            dst = root / arm
            dst.mkdir(exist_ok=True)
            binary = build(
                work,
                refs["C"],
                refs["G" if arm in "bd" else "OLD"],
                dst,
                refs["A" if arm in "cd" else "OLD"],
            )
            shutil.copy2(binary, dst / "pilot")


SITES = [("home", i) for i in (2, 1, 3, 4, 5)] + [
    ("ranch", 1),
    ("ranch", 2),
    ("factory", 2),
]


def cases(root):
    return [root / arm / f"{site}-{seed}" for site, seed in SITES for arm in "abcd"]


def start(folder, core):
    site, seed = folder.name.split("-")
    folder.mkdir()
    (folder / "core").write_text(str(core))
    os.mkfifo(folder / "permit", 0o600)
    env = dict(
        os.environ,
        SORTIE_DIRECTION="1",
        SORTIE_SECONDS="750",
        SORTIE_SEED=seed,
        SORTIE_MODE="phone",
        SORTIE_METRE="0",
        SORTIE_WITHOUT="",
    )
    # The worker can block inside Swift at a complete tick, keeping the
    # codec and all actors alive. It never inherits the slot file descriptors.
    with (folder / "worker.log").open("wb") as log:
        fd = os.open(folder / "permit", os.O_RDWR)
        try:
            child = subprocess.Popen(
                [
                    "taskset",
                    "-c",
                    str(core),
                    sys.executable,
                    __file__,
                    "fly",
                    folder,
                    site,
                ],
                env=env,
                stdin=fd,
                stdout=log,
                stderr=log,
                close_fds=True,
                start_new_session=True,
            )
        finally:
            os.close(fd)
    print("Started", folder, core, flush=True)
    return child


def fly(folder, site):
    result = subprocess.run(
        [
            folder.parent / "pilot",
            "loss",
            site,
            folder,
            sys.executable,
            HERE / "codec.py",
        ],
        check=False,
    )
    (folder / "exit.tmp").write_text(str(result.returncode))
    (folder / "exit.tmp").replace(folder / "exit")


def resume(folder):
    if not (folder / "waiting").exists():
        raise RuntimeError(f"Not parked: {folder}")
    fd = os.open(folder / "permit", os.O_WRONLY | os.O_NONBLOCK)
    try:
        (folder / "waiting").unlink()
        (folder / "pause").unlink()
        os.write(fd, b"resume\n")
    finally:
        os.close(fd)
    print("Resumed", folder, flush=True)


def slice_run(root, seconds):
    """One compile slot. Park all live workers before returning."""
    if not 1 <= seconds <= 225:
        raise ValueError("slot length")
    cores = sorted(os.sched_getaffinity(0))[:4]
    end = time.monotonic() + seconds
    jobs = cases(root)
    children = []
    active = {}
    for d in jobs:
        if d.is_dir() and not (d / "exit").exists():
            core = int((d / "core").read_text())
            if core in active or core not in cores or not (d / "waiting").exists():
                raise RuntimeError(f"Inconsistent live flight {d}")
            active[core] = d
    errors = []
    try:
        for d in active.values():
            resume(d)
        while time.monotonic() < end:
            for core, d in list(active.items()):
                if (d / "exit").exists():
                    print("Finished", d, flush=True)
                    del active[core]
            for child in children:
                child.poll()
            errors = [
                d
                for d in jobs
                if (d / "exit").exists() and (d / "exit").read_text() != "0"
            ]
            if errors:
                break
            for core in cores:
                if core in active:
                    continue
                d = next((job for job in jobs if not job.exists()), None)
                if d and (seconds <= 30 or end - time.monotonic() > 30):
                    children.append(start(d, core))
                    active[core] = d
            if not active:
                break
            time.sleep(0.25)
    finally:
        for d in active.values():
            (d / "pause").touch()
        for d in active.values():
            while not ((d / "exit").exists() or (d / "waiting").exists()):
                time.sleep(0.1)
            if (d / "waiting").exists():
                print("Parked", d, (d / "waiting").read_text(), flush=True)
    if errors:
        raise RuntimeError(f"Inspect worker logs {errors}")
    if all((d / "exit").exists() and (d / "exit").read_text() == "0" for d in jobs):
        (root / "finished").touch()


if __name__ == "__main__":
    root = Path(sys.argv[2]).resolve()
    if sys.argv[1] == "build":
        binaries(root)
    elif sys.argv[1] == "slice":
        slice_run(root, int(sys.argv[3]))
    elif sys.argv[1] == "fly":
        fly(root, sys.argv[3])
    else:
        raise ValueError("Unknown command")
