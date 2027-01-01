"""Host-only judge. The socket accepts bytes, never paths or executable objects."""

import contextlib
import ctypes
import json
import os
import signal
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from agent.geometry import Frame

from .archive import Archive
from .batch import renderer
from .inputs import frames
from .model import Row, load_glb
from .scores import distance, measure, region

ROOT = Path(__file__).resolve().parents[1]
# The pure policy module isn't shipped in the published kit.
sys.path.append(str(ROOT.parent / "live" / "agent"))
from model_ratchet import assess


class Judge:
    def __init__(self, private: Path, *, record: bool = True, solid: bool = False):
        self.solid = solid
        self.record = record
        self.private = private
        self.cameras = frames(private)
        self.metric = distance()
        # The reference is immutable until a promotion. Score it twice before
        # readiness, retaining the paired samples rather than photos or renders.
        with renderer(load_glb((private / "scan.glb").read_bytes()).geometry()) as draw:
            self.best = [measure(draw, f, self.metric) for f in self.cameras]
            self.repeat = [measure(draw, f, self.metric) for f in self.cameras]
        self.versions: list[Row] = []

    def propose(self, data: bytes) -> Row:
        candidate = load_glb(data, final=True, solid=self.solid).geometry()
        regions: list[Row] = []

        def seen(
            camera: Frame, image: np.ndarray, depth: np.ndarray, metrics: dict[str, float]
        ) -> None:
            if found := region(camera, image, depth, metrics):
                regions.append(found)

        with renderer(candidate) as draw:
            after = [measure(draw, f, self.metric, seen=seen) for f in self.cameras]
        refs = [f.ref for f in self.cameras]
        samples = [
            {"ref": key, "before": a, "repeat": b, "score": c}
            for key, a, b, c in zip(refs, self.best, self.repeat, after, strict=True)
        ]
        result = assess(samples, refs)
        worst = sorted(regions, key=lambda r: -r["lpips"])[:3]
        reply = {
            "kept": result.improved,
            "before": result.before,
            "score": result.score,
            "worst": worst,
        }
        entry: Row = dict(reply)
        if result.improved:
            # Each accepted candidate supplies the next first measurement.
            # Take a second independent pass for the live policy's noise floor.
            with renderer(candidate) as draw:
                repeat = [measure(draw, f, self.metric) for f in self.cameras]
            self.best, self.repeat = after, repeat
            if self.record:
                path = self.private / f"version-{len(self.versions) + 1}.glb"
                with path.open("xb") as target:
                    target.write(data)
                entry["file"] = path.name
        if not self.record:
            return reply
        self.versions.append(entry)
        with (self.private / "versions.jsonl").open("a") as log:
            print(json.dumps(entry, allow_nan=False), file=log)
        return reply


def serve(
    folder: Path, listener: socket.socket, out: Path | None = None, *, solid: bool = False
) -> None:
    archive = Archive(out) if out else None
    judge_process = Judge(folder, record=out is None, solid=solid)
    print("ready", flush=True)
    while True:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(60)
            try:
                with conn.makefile("rb") as stream:
                    data = stream.read()
                row = archive.submit(data) if archive else None
                try:
                    reply = judge_process.propose(data)
                except Exception:
                    if archive and row:
                        archive.record(row, judge="refused")
                    raise
                if archive and row:
                    archive.record(
                        row,
                        data if reply["kept"] else None,
                        judge="accepted" if reply["kept"] else "refused",
                        **reply,
                    )
                message = json.dumps(reply, allow_nan=False).encode()
            except Exception:  # noqa: BLE001 - sanitize all GL and decoder failures here.
                # Neither decoder errors nor paths or frame identifiers cross the boundary.
                message = b'{"error":"proposal refused"}'
            try:
                conn.sendall(message)
            except OSError:
                pass


JudgeEndpoint = tuple[Path, Callable[[], int | None]]


@contextmanager
def judging(private: Path) -> Iterator[Path]:
    with monitored_judge(private) as (path, _):
        yield path


def monitored_judge(
    private: Path, out: Path | None = None, *, solid: bool = False
) -> contextlib.AbstractContextManager[JudgeEndpoint]:
    return service("solid-judge" if solid else "judge", private, *([out] if out else []))


@contextmanager
def service(name: str, *paths: Path) -> Iterator[JudgeEndpoint]:
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        path = Path(tmp) / f"{name}.sock"
        listener.bind(str(path))
        listener.listen()
        fd = listener.fileno()
        with subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-m",
                "room_bench.judging",
                name,
                str(os.getpid()),
                str(fd),
                *(p.resolve() for p in paths),
            ],
            cwd=ROOT,
            pass_fds=(fd,),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        ) as process:
            try:
                assert process.stdout
                if process.stdout.readline() != b"ready\n":
                    raise RuntimeError(f"{name} could not start")
                yield path, process.poll
            finally:
                process.terminate()


if __name__ == "__main__":
    _, name, parent, fd_arg, *args = sys.argv
    # Linux PR_SET_PDEATHSIG also covers SIGKILL of the supervisor.
    if ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0) or os.getppid() != int(parent):
        sys.exit(1)
    sock = socket.socket(fileno=int(fd_arg))
    if name == "gate":
        from .gate import Gate

        Gate(Path(args[0]), Path(args[1]), Path(args[2]), Path(args[3])).serve(sock)
    else:
        serve(
            Path(args[0]),
            sock,
            Path(args[1]) if len(args) > 1 else None,
            solid=name == "solid-judge",
        )
