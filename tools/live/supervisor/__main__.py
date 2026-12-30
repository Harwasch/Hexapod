"""One live builder machine. The API retains the room admin credentials.

Idle exit (cost cap): with no active scene, no worker group and no recent wake for
SERVICES_IDLE_EXIT_S, the supervisor exits 0. fly.toml restarts it only on a failure, so
the machine stays stopped until the API starts it again (POST /live/wake, or a phone
grant: apps/api/app/services/live_wake.py). The API reports how long ago something
asked for the live services in the `X-Live-Wanted-Age` header of /scenes/active, so an
app left open keeps the machine up for the same window after its last wake.

One builder per scan: on Fly several of these machines run, and each tells the API who it
is (`X-Live-Builder`) and what it holds. The API answers with that machine's scenes only
(apps/api/app/services/live_builders.py). Run anywhere else, it takes every active scene.
"""

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import IO, BinaryIO
from urllib.request import Request, urlopen
from uuid import UUID

# change owns mover tracking, registration gating and the refinement consumer.
# vision estimates camera positions for browser cameras (idle without one).
# Modeling runs separately under scene-modeling.service on HWGeekom.
WORKERS = ("buildup", "change", "refine", "vision")


def log(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}), flush=True)


class Active(list[str]):
    """Active scene ids, plus seconds since the API last saw a wake (None: never)."""

    wanted_age: float | None = None
    draw: frozenset[str] = frozenset()
    draw_only: frozenset[str] = frozenset()


def wanted_age(value: object) -> float | None:
    try:
        age = float(str(value))
    except (TypeError, ValueError):
        return None
    return age if 0 <= age < 1e9 else None


class NotAssigned(ValueError):
    """The API answered every scene instead of this machine's. Building them would
    duplicate the other machines' work, so the API must be deployed first."""


def discover(
    base: str, builder: str | None = None, slots: int = 1, held: Collection[str] = ()
) -> Active:
    request = Request(base + "/scenes/active")
    if builder:
        request.add_header("X-Live-Builder", builder)
        request.add_header("X-Live-Builder-Slots", str(slots))
        request.add_header("X-Live-Builder-Scenes", ",".join(held))
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["API_WRITE_TOKEN"])
    with urlopen(request, timeout=9) as response:
        ids = json.load(response)
        draw = response.headers.get("X-Live-Draw")
        draw_only = response.headers.get("X-Live-Draw-Only")
        age = wanted_age(response.headers.get("X-Live-Wanted-Age"))
        if builder and response.headers.get("X-Live-Builder") != builder:
            raise NotAssigned
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError("Invalid scene list")
    active = Active(str(UUID(i)) for i in ids)
    active.wanted_age = age
    if isinstance(draw, str):
        active.draw = frozenset(draw.split(","))
    if isinstance(draw_only, str):
        active.draw_only = frozenset(draw_only.split(","))
    return active


_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\w+)')
# A dotted class name, ending in a conventional suffix, followed by ":" or the
# end of the line. Nothing after it is kept.
_EXCEPTION = re.compile(
    r"^((?:[A-Za-z_]\w{0,40}\.){0,6}[A-Z]\w{0,60}?"
    r"(?:Error|Exception|Exit|Interrupt|Timeout|TimeoutError|Expired))(?::|$)"
)
_EVENT_FIELDS = {
    "draw_step": {"worker", "scene", "step", "ms", "ok"},
    "room_joined": {"worker", "scene", "path"},
    "room_join_failed": {"worker", "scene", "stage", "reason"},
    "gpu_budget": {"state"},
    "mesh_remove_burst_ignored": {"reason", "removes", "chunks"},
}
STDERR_LIMIT = 1 << 20  # bytes kept per worker; older diagnostics are discarded


def stderr_path(folder: Path, name: str, url: str) -> Path:
    return folder / f"{name}-{url.rsplit('/', 1)[1]}.stderr"


def failure_tail(path: Path, limit: int = 12) -> list[str]:
    """Frame locations and the exception class of a dead worker's last traceback.

    Arbitrary stderr text (libwebrtc diagnostics, exception messages) may carry
    ICE credentials or tokens, so nothing but code locations and class names
    leaves the machine. The raw file stays local.
    """
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 65536))
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return []
    start = max((i for i, line in enumerate(lines) if line.startswith("Traceback")), default=None)
    if start is None:
        return []
    kept: list[str] = []
    for line in lines[start + 1 :]:
        if frame := _FRAME.match(line):
            file, number, function = frame.groups()
            kept.append(f"{file.rsplit('/', 2)[-2:][-1]}:{number} in {function}")
        elif exception := _EXCEPTION.match(line):
            kept.append(exception.group(1))
    return kept[-limit:]


def trim(path: Path) -> None:
    """Bound a running worker's stderr. The child appends, so truncation is safe."""
    try:
        if path.stat().st_size > STDERR_LIMIT:
            os.truncate(path, 0)
    except OSError:
        return


def local(path: Path) -> BinaryIO:
    """Append to a machine-local diagnostics file only this user can read."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab")


def relay(stream: IO[bytes], path: Path) -> None:
    """Forward a worker's structured stdout events. Everything else stays local.

    A line reaches stdout (Fly logs) only when it is one JSON object with an
    `event` name, as `link.join` and the workers print. Any other text a native
    library writes to stdout goes to the bounded local stderr file instead.
    """
    for raw in stream:
        try:
            value = json.loads(raw)
        except ValueError:
            value = None
        fields = _EVENT_FIELDS.get(str(value.get("event"))) if isinstance(value, dict) else None
        if (
            fields is not None
            and value.keys() <= fields | {"event"}
            and all(type(v) in (str, int, type(None)) for v in value.values())
        ):
            print(json.dumps(value), flush=True)
        else:
            with local(path) as file:
                file.write(raw)
    stream.close()


def spawn(name: str, url: str, folder: Path) -> subprocess.Popen:
    args = [sys.executable, "-m", name, url]
    if name == "refine":
        args.append(str(folder / f"refine-{url.rsplit('/', 1)[1]}.sqlite"))
    # Native RTC diagnostics may contain ICE credentials: stderr stays in a
    # machine-local file (mode 0600, inside the supervisor's 0700 temporary
    # folder, bounded by `trim`, deleted with the scene) and only a filtered
    # traceback reaches the logs. Stdout is relayed through the same filter.
    path = stderr_path(folder, name, url)
    with local(path) as err:
        child = subprocess.Popen(
            args,
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, SCENE_URL=url, LIVE_STATE=str(folder)),
            stdout=subprocess.PIPE,
            stderr=err,
        )
    if name != "draw" and hasattr(os, "setpriority"):
        # The supervisor already has relay threads, so avoid preexec_fn.
        try:
            os.setpriority(os.PRIO_PROCESS, child.pid, 10)
        except OSError:
            pass
    if child.stdout is not None:
        Thread(target=relay, args=(child.stdout, path), daemon=True).start()
    return child


@dataclass
class Child:
    process: subprocess.Popen | None = None
    started: float = 0
    retry: float = 0
    delay: int = 1

    def failed(
        self, now: float, scene: str, name: str, code: int | None, tail: list[str] | None = None
    ) -> None:
        self.process = None
        self.retry = now + self.delay
        log(
            "worker_exit",
            scene=scene,
            worker=name,
            code=code,
            retry_seconds=self.delay,
            error=tail or [],
        )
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
        idle_exit: float = 0,
        now: float = 0,
    ):
        if limit < 1:
            raise ValueError("MAX_SCENES must be positive")
        if idle_exit < 0:
            raise ValueError("SERVICES_IDLE_EXIT_S must not be negative")
        self.base, self.folder = base, folder
        self.limit, self.grace = limit, grace
        self.poll, self.start = poll, start
        self.groups: dict[str, Group] = {}
        # Booting counts as wanted: whatever started this machine expects it up.
        self.idle_exit, self.busy = idle_exit, now
        self.latencies: deque[float] = deque(maxlen=30)
        self.polls = 0

    def idle(self, now: float) -> bool:
        """True once nothing has needed the services for `idle_exit` seconds. 0 never."""
        if self.groups:
            self.busy = now
        return self.idle_exit > 0 and now - self.busy >= self.idle_exit

    def measured(self, seconds: float) -> None:
        """API round trips, logged every 60 polls (2 to 4 min): the region choice's evidence."""
        self.latencies.append(seconds * 1000)
        self.polls += 1
        if self.polls % 60 == 0:
            ordered = sorted(self.latencies)
            log(
                "api_latency",
                p50_ms=round(ordered[len(ordered) // 2]),
                max_ms=round(ordered[-1]),
                samples=len(ordered),
            )

    def stop(self, scene: str) -> None:
        group = self.groups.pop(scene)
        children = [c.process for c in group.children.values() if c.process is not None]
        for child in children:
            child.terminate()
        # buildup.serve allows ten seconds for its final HTTP mesh drain.
        until = time.monotonic() + 12
        for child in children:
            try:
                child.wait(timeout=max(0, until - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        # The queue is reconstructible from committed events on reactivation.
        for path in self.folder.glob(f"refine-{scene}.sqlite*"):
            path.unlink(missing_ok=True)
        for path in self.folder.glob(f"*-{scene}.stderr"):
            path.unlink(missing_ok=True)
        log("scene_stop", scene=scene)

    def tick(self, now: float) -> None:
        if self.groups:
            self.busy = now
        began = time.monotonic()
        try:
            active = self.poll(self.base)
        except (OSError, ValueError) as exc:
            log("discovery_failed", error=type(exc).__name__, status=getattr(exc, "code", None))
            # An API outage is not a negative presence sample. It does not keep the
            # machine up either: with no group running, the idle clock still runs.
        else:
            self.measured(time.monotonic() - began)
            if active:
                self.busy = now
            age = getattr(active, "wanted_age", None)
            if age is not None:
                self.busy = max(self.busy, now - age)
            for scene, group in list(self.groups.items()):
                if scene in active:
                    group.idle = None
                elif group.idle is None:
                    group.idle = now
                elif now - group.idle >= self.grace:
                    # Exclude new jobs through termination. Busy workers get another
                    # poll, and a returning sensor can still reclaim the group.
                    path = self.folder / f"jobs-{scene}.lock"
                    with path.open("a") as jobs:
                        try:
                            fcntl.flock(jobs, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            continue
                        self.stop(scene)
                    path.unlink(missing_ok=True)
            for scene in active:
                if scene not in self.groups:
                    if len(self.groups) >= self.limit:
                        continue
                    self.groups[scene] = Group(children={})
                    log("scene_start", scene=scene)
                children = self.groups[scene].children
                if scene not in getattr(active, "draw_only", ()):
                    for name in WORKERS:
                        children.setdefault(name, Child())
                if scene in getattr(active, "draw", ()):
                    children.setdefault("draw", Child())
                elif "draw" in children:
                    process = children.pop("draw").process
                    if process is not None:
                        process.terminate()
                        try:
                            process.wait(timeout=12)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
        for scene, group in self.groups.items():
            for name, child in group.children.items():
                if child.process is not None:
                    trim(stderr_path(self.folder, name, self.base + "/scenes/" + scene))
                    code = child.process.poll()
                    if now - child.started >= 120:
                        child.delay = 1
                    if code is not None:
                        url = self.base + "/scenes/" + scene
                        tail = failure_tail(stderr_path(self.folder, name, url)) if code else []
                        child.failed(now, scene, name, code, tail)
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
    limit = int(os.getenv("MAX_SCENES", "2"))
    builder = os.getenv("FLY_MACHINE_ID")
    with tempfile.TemporaryDirectory() as state:
        supervisor = Supervisor(
            os.environ["API_BASE_URL"].rstrip("/"),
            Path(state),
            limit,
            poll=lambda base: discover(base, builder, limit, list(supervisor.groups)),
            idle_exit=float(os.getenv("SERVICES_IDLE_EXIT_S", "0")),
            now=time.monotonic(),
        )
        try:
            while not stopped.is_set():
                now = time.monotonic()
                supervisor.tick(now)
                if supervisor.idle(now):
                    # Exit 0: fly.toml restarts only on failure, so the machine stays
                    # stopped until the API starts it again.
                    log("services_idle_exit", idle_seconds=round(now - supervisor.busy))
                    break
                # A machine that already builds a scan is seldom the one a new scan needs.
                stopped.wait(4 if supervisor.groups else 2)
        finally:
            for scene in list(supervisor.groups):
                supervisor.stop(scene)


if __name__ == "__main__":
    main()
