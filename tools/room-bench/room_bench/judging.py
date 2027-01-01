"""Host-only judge. The socket accepts bytes, never paths or executable objects."""

import json
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from agent.geometry import Frame

from .batch import renderer
from .inputs import frames
from .model import Row, load_glb
from .scores import distance, measure, region

ROOT = Path(__file__).resolve().parents[1]
# The pure policy module isn't shipped in the published kit.
sys.path.append(str(ROOT.parent / "live" / "agent"))
from model_ratchet import assess


class Judge:
    def __init__(self, private: Path):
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
        candidate = load_glb(data, final=True).geometry()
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
            path = self.private / f"version-{len(self.versions) + 1}.glb"
            with path.open("xb") as target:
                target.write(data)
            self.best, self.repeat = after, repeat
            entry["file"] = path.name
        self.versions.append(entry)
        with (self.private / "versions.jsonl").open("a") as log:
            print(json.dumps(entry, allow_nan=False), file=log)
        return reply


def serve(folder: Path, listener: socket.socket) -> None:
    judge_process = Judge(folder)
    print("ready", flush=True)
    while True:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(60)
            try:
                with conn.makefile("rb") as stream:
                    reply = judge_process.propose(stream.read())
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


@contextmanager
def monitored_judge(private: Path) -> Iterator[JudgeEndpoint]:
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as listener:
        path = Path(tmp) / "judge.sock"
        listener.bind(str(path))
        listener.listen()
        fd = listener.fileno()
        with subprocess.Popen(
            [sys.executable, "-u", "-m", "room_bench.judging", private.resolve(), str(fd)],
            cwd=ROOT,
            pass_fds=(fd,),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        ) as process:
            try:
                assert process.stdout
                if process.stdout.readline() != b"ready\n":
                    raise RuntimeError("judge could not start")
                yield path, process.poll
            finally:
                process.terminate()


if __name__ == "__main__":
    serve(Path(sys.argv[1]), socket.socket(fileno=int(sys.argv[2])))
