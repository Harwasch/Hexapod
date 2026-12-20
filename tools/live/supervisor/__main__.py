"""One supervisor machine. The API retains the room admin credentials."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from urllib.request import Request, urlopen
from uuid import UUID

# change owns mover tracking, registration gating and the refinement consumer.
WORKERS = ("buildup", "agent", "change", "refine")


def log(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}), flush=True)


def discover(base: str) -> list[str]:
    request = Request(base + "/scenes/active")
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["API_WRITE_TOKEN"])
    with urlopen(request, timeout=9) as response:
        ids = json.load(response)
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError("Invalid scene list")
    return [str(UUID(i)) for i in ids]


def spawn(name: str, url: str, folder: Path) -> subprocess.Popen:
    args = [sys.executable, "-m", name, url]
    if name == "refine":
        args.append(str(folder / f"refine-{url.rsplit('/', 1)[1]}.sqlite"))
    # Native RTC diagnostics may contain ICE credentials.
    return subprocess.Popen(
        args,
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, SCENE_URL=url, LIVE_STATE=str(folder)),
        stderr=subprocess.DEVNULL,
    )


@dataclass
class Child:
    process: subprocess.Popen | None = None
    started: float = 0
    retry: float = 0
    delay: int = 1

    def failed(self, now: float, scene: str, name: str, code: int | None) -> None:
        self.process = None
        self.retry = now + self.delay
        log("worker_exit", scene=scene, worker=name, code=code, retry_seconds=self.delay)
        self.delay = min(60, self.delay * 2)


@dataclass
class Group:
    children: dict[str, Child] = field(default_factory=lambda: {n: Child() for n in WORKERS})
    idle: float | None = None


class Supervisor:
    def __init__(
        self,
        base: str,
        folder: Path,
        limit: int = 2,
        grace: float = 30,
        poll: Callable[[str], list[str]] = discover,
        start: Callable[[str, str, Path], subprocess.Popen] = spawn,
    ):
        if limit < 1:
            raise ValueError("MAX_SCENES must be positive")
        self.base, self.folder = base, folder
        self.limit, self.grace = limit, grace
        self.poll, self.start = poll, start
        self.groups: dict[str, Group] = {}

    def stop(self, scene: str) -> None:
        group = self.groups.pop(scene)
        children = [c.process for c in group.children.values() if c.process is not None]
        for child in children:
            child.terminate()
        until = time.monotonic() + 4
        for child in children:
            try:
                child.wait(timeout=max(0, until - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        # The queue is reconstructible from committed events on reactivation.
        for path in self.folder.glob(f"refine-{scene}.sqlite*"):
            path.unlink(missing_ok=True)
        log("scene_stop", scene=scene)

    def tick(self, now: float) -> None:
        try:
            active = self.poll(self.base)
        except (OSError, ValueError) as exc:
            log("discovery_failed", error=type(exc).__name__, status=getattr(exc, "code", None))
            # An API outage is not a negative presence sample.
        else:
            for scene, group in list(self.groups.items()):
                if scene in active:
                    group.idle = None
                elif group.idle is None:
                    group.idle = now
                elif now - group.idle >= self.grace:
                    self.stop(scene)
            for scene in active:
                if len(self.groups) >= self.limit:
                    break
                if scene not in self.groups:
                    self.groups[scene] = Group()
                    log("scene_start", scene=scene)
        for scene, group in self.groups.items():
            for name, child in group.children.items():
                if child.process is not None:
                    code = child.process.poll()
                    if now - child.started >= 120:
                        child.delay = 1
                    if code is not None:
                        child.failed(now, scene, name, code)
                elif group.idle is None and now >= child.retry:
                    try:
                        child.process = self.start(
                            name, self.base + "/scenes/" + scene, self.folder
                        )
                        child.started = now
                        log("worker_start", scene=scene, worker=name, pid=child.process.pid)
                    except OSError:
                        child.failed(now, scene, name, None)


def main() -> None:
    if not os.getenv("API_WRITE_TOKEN"):
        raise SystemExit("API_WRITE_TOKEN required")
    stopped = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    with tempfile.TemporaryDirectory() as state:
        supervisor = Supervisor(
            os.environ["API_BASE_URL"].rstrip("/"), Path(state), int(os.getenv("MAX_SCENES", "2"))
        )
        try:
            while not stopped.is_set():
                supervisor.tick(time.monotonic())
                stopped.wait(2)
        finally:
            for scene in list(supervisor.groups):
                supervisor.stop(scene)


if __name__ == "__main__":
    main()
