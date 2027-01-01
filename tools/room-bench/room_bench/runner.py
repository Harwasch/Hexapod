"""Host supervisor for a single local build. Never runs Claude outside bwrap."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import pickle
import signal
import stat
import sys
import time
import uuid
from asyncio import wait_for
from contextlib import ExitStack, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

import msgspec
import trimesh

from . import egress, sandbox
from .archive import archived, verdict, write_journal
from .bridge import MIN_ROUND, Stop
from .inputs import Route, Session, local
from .judging import ROOT, JudgeEndpoint, monitored_judge, service
from .model import Model, Row, atomic, binary_chunk, header, load_glb, pack_glb, write_room

RUN_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError)
MODEL = "claude-opus-5-6"
DEFAULT_MINUTES = 90.0
LATE_SECONDS = 300.0
REPORT_FIELDS = ("fixedReasons", "leafyReasons", "scanReasons", "foliage", "removed")
TOOLS = "Bash,Read,Write,Edit,Glob,Grep"
DRAFTS = """/training/drafts holds object shapes with approximate textures. They may be slightly misplaced.
Both fit and paint work on these shapes or on objects you make yourself.
"""
EXTRA = f"""
Additional tools (all four are optional)
{DRAFTS}- fit NAME [--scale] moves and turns a named object to match measured depth, optionally adjusting its size.
- paint NAME bakes the real photos onto a named object and records unseen texels.
- overlaps [--fix] checks or repairs penetrations.
- physics builds convex collision children and runs gravity for three seconds.
All four accept --model INPUT.glb and --out NEW.glb.
"""
GUIDED = """Work with the tools on this build:
- Start by looking at every draft in /training/drafts and comparing it with the photos.
- For each large object: place its draft, run fit, then keep it or rebuild it yourself. Paint it from the photos.
- Judge each result with check and by looking at it. Never keep a result you can see is worse; undo it.
- Before your last proposal, run overlaps --fix and physics on the whole room and repair what they report.
- Write each choice to /room/choices.jsonl: object, draft kept, fitted or rebuilt, painted or not, and the reason in one line.
Leave at least 20 minutes for the whole-room steps.
This machine has little memory: keep all your running scripts together under 5 GB, or they will be stopped.
"""
SOLID = """
Solid rooms
This room will be used in a physics simulator, so every proposal is checked first. It is refused if the collision shapes of two objects, or an object and the room, overlap by more than 1 mm, if a movable object floats, if an object can't be turned into a solid, if its collision shape doesn't match it, or if anything movable shifts or tips during five seconds of gravity. A refusal names the objects, the distance and the direction to move them.
- The kit makes the collision shapes. You don't need to.
- For plants, trees, flowers, wreaths and garlands, give the object a matching class and say why in extras.leafy. The kit simplifies the leaves and fits the pot, trunk and base closely.
- A large flat surface more than 5 cm from clear training depth is refused. Move it or say why it should stay in extras.scanReason. On the shell, give a reason for each such surface by name, like floor or wall facing +x.
- Run solid [model.glb] --out NEW.glb while you place things, and early. Add --settle to let objects come to rest on what holds them up.
- Get shapes separate, solid and at rest first. Paint textures after that.
- When you paint a surface from photos, leave out pixels that show other objects standing on it or in front of it.
- Fill areas no photo shows with the object's own colour, never flat grey.
- Anything a person could pick up or move is movable. Only built-in or mounted things are fixed, with the reason in extras.fixedReason.
- The saved room is the newest proposal that passed the check. Propose a passing version early, then improve it.
- This machine has little memory: keep all your running scripts together under 5 GB, or they will be stopped.
"""


def use_solid(route: Route, guided: bool, without_drafts: bool, solid: bool | None) -> bool:
    allowed = route == "A" and not guided and not without_drafts
    if solid and not allowed:
        raise ValueError("--solid requires --route A without --guided or --without-drafts")
    return allowed if solid is None else solid


def check_guided(route: Route, without_drafts: bool) -> None:
    if route != "C" or without_drafts:
        raise ValueError("--guided requires --route C with drafts (omit --without-drafts)")


def invocation(
    route: Route,
    minutes: float,
    *,
    without_drafts: bool = False,
    guided: bool = False,
    solid: bool | None = None,
) -> list[str]:
    prompt = f"""Rebuild this room as a physically accurate 3D scene.
You have {minutes:g} minutes across all rounds. Work in /room. Save a valid room.glb
early, then update it atomically as you improve it. The session stops at the deadline.
Use only the supplied room data in /training. This includes room.json, its listed JPEGs,
axial uint16 mm depth (zero missing), and scan.glb. Poses are camera-to-world
[x,y,z,qx,qy,qz,qw]. Stay in scan coordinates, metres, +Y up. Python, trimesh and Blender
are available. Do not access login files, network services or other sessions.
Match the visible geometry, colours and physical supports. Write a self-contained GLB
with one named mesh node per object and one fixed shell of class shell. Give each node
extras class, movable (boolean), material, massKg, massSource (estimated unless measured)
and collision (static for fixed geometry or an array of convex mesh child node names).
You can use room_bench.model.Model(meshes, rows).encode() on world-space trimesh meshes.
Validate with room_bench.model.load_glb(data, final=True). The host writes room.json.
Use check [model.glb] --out NEW_DIRECTORY for training scores and comparisons.
Use propose [model.glb] to submit valid candidates. The host saves the latest accepted
proposal, otherwise your final room.glb. Keep improving until time expires.
"""
    if use_solid(route, guided, without_drafts, solid):
        prompt += SOLID
    if route == "C":
        prompt += EXTRA.replace(DRAFTS, "") if without_drafts else EXTRA
    if guided:
        check_guided(route, without_drafts)
        prompt += GUIDED
    return [
        "claude",
        "-p",
        prompt,
        "--model",
        MODEL,
        "--effort",
        "high",
        "--safe-mode",
        "--no-chrome",
        "--add-dir",
        "/training",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--disallowedTools",
        "mcp__*",
        "--setting-sources",
        "",
        "--settings",
        '{"disableAllHooks":true,"enabledPlugins":{}}',
        "--permission-mode",
        "dontAsk",
        "--tools",
        TOOLS,
        "--allowedTools",
        TOOLS,
    ]


def baseline(data: bytes) -> bytes:
    """A labelled last resort for a deadline before the first valid checkpoint."""
    doc = header(data)
    # An unlabelled scan cannot have a final shell. Skip a second full decode.
    if any("mesh" in n and "collision" in n.get("extras", {}) for n in doc["nodes"]):
        try:
            load_glb(data, final=True).geometry()
            return data
        except ValueError:
            pass
    model = load_glb(data)
    names = [r["name"] for r in model.rows]
    shell = next((n for n in names if n.lower() in ("shell", "floor")), None)
    fixed = {
        "movable": False,
        "collision": "static",
        "material": "unknown",
        "massKg": 0,
        "massSource": "estimated",
    }
    if shell is None and len(names) == 1:
        # Preserve the texture, indices and binary chunk of an unsegmented scan.
        shell = names[0]
    if shell is None:
        # No segmentation evidence. Preserve all geometry as one static scan.
        mesh = trimesh.util.concatenate(list(model.meshes.values()))
        if not isinstance(mesh, trimesh.Trimesh):
            raise ValueError("cannot prepare scan fallback")
        return Model({"shell": mesh}, [{"name": "shell", "class": "shell", **fixed}]).encode()
    for node in doc["nodes"]:
        if "mesh" in node:
            node["extras"] = {
                **fixed,
                "class": "shell" if node["name"] == shell else "unclassified",
            }
    return pack_glb(doc, binary_chunk(data))


def records(path: Path) -> list[Row]:
    """A signal may interrupt the final JSONL append. Never follow a workspace link."""
    result = []
    if not path.is_symlink() and path.is_file():
        with path.open("rb") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                    if isinstance(entry, dict):
                        json.dumps(entry, allow_nan=False)
                        result.append(entry)
                except (ValueError, RecursionError):
                    continue
    return result


def read_choices(path: Path) -> tuple[str, bytes | None]:
    """Validate the exact bytes to publish, without following links or blocking on pipes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return "invalid", None
            data = stream.read(1_000_000)
        if len(data) >= 1_000_000:
            return "invalid", None
        for line in data.split(b"\n"):
            if line.strip():
                msgspec.json.decode(line)
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError, msgspec.DecodeError, RecursionError):
        return "invalid", None
    return "saved", data


def tool_calls(path: Path) -> list[Row]:
    calls: list[Row] = []
    pending: dict[str, int] = {}
    for entry in records(path):
        key = entry.pop("call", None)
        if isinstance(key, str):
            if entry.get("unfinished"):
                pending[key] = len(calls)
            elif key in pending:
                calls[pending.pop(key)] = entry
                continue
        calls.append(entry)
    return calls


def select(
    job: Session, versions: list[Row], folder: Path, *, solid: bool
) -> tuple[bytes, str, bytes | None, Row]:
    root = job.work.parent
    kept = next((r for r in reversed(versions) if r["kept"]), None)
    info: Row = {}
    if solid:
        from .solid import LIMITS, check

        info = {
            "solid": "passed" if kept else "failed",
            "limits": json.loads(json.dumps(asdict(LIMITS))),
        }
    last: bytes | None
    try:
        last = local(job.work, "room.glb").read_bytes()
        if solid and not kept:
            result = check(last, root / "cache", fallback=True)
            load_glb(result.data, final=True, solid=True).geometry()
            info.update(**result.counts, **result.metadata())
            return result.data, "room.glb", last, info
        load_glb(last, final=not solid, require_metadata=solid, solid=solid).geometry()
    except Exception:  # noqa: BLE001 - interrupted GLBs can fail in any decoder.
        last = None
    if kept:
        if solid:
            info.update(
                **kept["counts"],
                **{key: kept[key] for key in REPORT_FIELDS},
            )
        return local(folder, kept["file"]).read_bytes(), kept["file"], last, info
    if last is not None:
        return last, "room.glb", last, info
    data = (root / "fallback.glb").read_bytes()
    if solid:
        result = check(data, root / "cache", fallback=True)
        load_glb(result.data, final=True, solid=True).geometry()
        data = result.data
        info.update(**result.counts, **result.metadata())
    return data, "scan-fallback", None, info


@dataclass
class Progress:
    """Accept only typed status events, including an interrupted final round."""

    rounds: list[Row] = field(default_factory=list)
    stop: Stop = Stop.SANDBOX
    started: float | None = None
    sig: int | None = None

    async def read(self, stream: asyncio.StreamReader) -> None:
        async for line in stream:
            match line.split():
                case [b"start", when]:
                    self.started = float(when)
                case [b"end", duration, raw]:
                    code = int(raw)
                    self.sig = -code if code < 0 else None
                    self.rounds.append(
                        {"seconds": float(duration), "exitCode": 128 - code if code < 0 else code}
                    )
                    self.started = None
                case [b"stop", reason]:
                    self.stop = Stop(reason.decode("ascii"))


async def execute(
    job: Session,
    login: sandbox.Claude,
    judge: JudgeEndpoint,
    proxy: Path,
    minutes: float,
    *,
    guided: bool = False,
    gate: JudgeEndpoint | None = None,
) -> tuple[int, float, Progress]:
    start = time.monotonic()
    deadline = start + minutes * 60
    argv = invocation(
        job.route,
        minutes,
        without_drafts=job.route == "C" and not (job.training / "drafts").is_dir(),
        guided=guided,
        solid=gate is not None,
    )
    endpoint, poll_judge = judge
    command = sandbox.command(
        job,
        gate[0] if gate else endpoint,
        ["--guided", *argv] if guided else argv,
        https_socket=proxy,
        claude=login,
        deadline=deadline,
        solid=gate is not None,
    )
    # Only the bridge writes to this pipe. Claude stdout and stderr go to /dev/null.
    child = await asyncio.create_subprocess_exec(
        *command,
        cwd=job.work,
        env={},
        start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert child.stdout is not None
    progress = Progress()
    reader = asyncio.create_task(progress.read(child.stdout))
    exited = asyncio.create_task(child.wait())

    async def supervise() -> int:
        while not exited.done():
            status = poll_judge()
            reason = Stop.JUDGE
            if status is None and gate:
                status = gate[1]()
                reason = Stop.GATE
            # Give concurrent sandbox completion or the hard cutoff priority.
            await asyncio.wait([exited], timeout=0.25)
            if status is not None and child.returncode is None and progress.stop == Stop.SANDBOX:
                progress.stop = reason
                return status
        return exited.result()

    hard_stop = False
    try:
        code = await wait_for(supervise(), deadline - time.monotonic())
    except TimeoutError:
        hard_stop = True
        code = 124
    finally:
        if child.returncode is None:
            # The bridge normally interrupts Claude first. Kill bwrap's supervisor
            # too if needed. --die-with-parent tears down the PID namespace.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await exited
        await reader
    end = time.monotonic()
    if hard_stop:
        progress.stop = Stop.DEADLINE
        if progress.started is not None:
            progress.rounds.append({"seconds": deadline - progress.started, "exitCode": 124})
    elif progress.stop in (Stop.JUDGE, Stop.GATE) and progress.started is not None:
        progress.rounds.append(
            {"seconds": end - progress.started, "exitCode": 128 + signal.SIGKILL}
        )
    return code, end - start, progress


def signal_name(sig: int) -> str:
    try:
        return signal.Signals(sig).name
    except ValueError:  # Real-time signals may have no Python enum name.
        return f"signal {sig}"


def outcome(progress: Progress, code: int, source: str) -> Row:
    """Only process status and fixed labels cross into the public report."""
    deadline = progress.stop == Stop.DEADLINE
    sig = None
    reason = None
    if progress.stop in (Stop.JUDGE, Stop.GATE):
        name = "gate" if progress.stop == Stop.GATE else "judge"
        if code < 0:
            sig = -code
            code = 128 + sig
            reason = f"{name} received {signal_name(sig)} before deadline"
        else:
            reason = f"{name} exited {code} before deadline"
    elif code < 0 or (not deadline and progress.sig and code == 128 + progress.sig):
        sig = -code if code < 0 else code - 128
        phase = "sandbox" if code < 0 else "builder"
        reason = f"{phase} received {signal_name(sig)} before deadline"
    elif code and progress.stop in (Stop.SHORT, Stop.RETRIES, Stop.TOO_LITTLE_TIME):
        reason = f"builder exited {code} before deadline"
    elif code == 126:
        reason = "builder executable failed to start"
    elif code and not deadline:
        reason = f"sandbox startup exited {code} before builder launch"
    elif not progress.rounds and progress.stop == Stop.TOO_LITTLE_TIME:
        reason = "less than three minutes available for the first round"
    elif source == "scan-fallback":
        reason = (
            "no valid builder checkpoint at deadline"
            if deadline
            else "no valid builder checkpoint on exit"
        )
    return {
        "exitCode": code,
        "signal": sig,
        "deadline": deadline,
        "failureReason": reason,
        "rounds": progress.rounds,
        "stopReason": progress.stop.value,
    }


async def stage(
    room: Path, dest: Path, route: Route, *, without_drafts: bool, guided: bool
) -> Session:
    """Reap the setup interpreter and its decoded textures before starting the judge."""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-P",
        "-m",
        "room_bench.setup",
        room.absolute(),
        dest,
        route,
        *(["--without-drafts"] if without_drafts else []),
        *(["--guided"] if guided else []),
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        stdin=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code = await child.wait()
    finally:
        if child.returncode is None:
            with suppress(ProcessLookupError):
                child.kill()
            await child.wait()
    if code < 0:
        hint = " (out of memory?)" if -code == signal.SIGKILL else ""
        raise RuntimeError(f"room setup was killed by {signal_name(-code)}{hint}")
    if code:
        # Only our own child writes this private file, before any sandbox exists.
        error = dest.parent / "setup.error"
        if code == 1 and error.is_file():
            raise pickle.loads(error.read_bytes())
        raise RuntimeError(f"room setup exited with status {code}")
    return Session(route, dest / "training", dest / "judge", dest / "work")


async def late_request(endpoint: Path, data: bytes) -> Row:
    reader, writer = await asyncio.open_unix_connection(endpoint)
    try:
        writer.write(data)
        await writer.drain()
        writer.write_eof()
        reply: Row = json.loads(await reader.read())
        return reply
    finally:
        writer.close()


async def drain_gate(
    folder: Path, cache: Path, gate: JudgeEndpoint, judge: JudgeEndpoint, deadline: float
) -> tuple[str | None, str | None]:
    """Close admission to the judge, leaving the gate as sole journal writer."""
    cache.mkdir(exist_ok=True)
    (cache / "finished").touch()
    versions = records(folder / "proposals.jsonl")
    row = next((r for r in reversed(versions) if r["kept"]), None)
    if not row or "score" in row:
        return None, None
    claim = cache / row["file"]
    while claim.exists():
        if judge[1]() is not None:
            return row["file"], "Judge stopped before returning a score."
        if gate[1]() is not None:
            return row["file"], "Gate stopped while waiting for a score."
        if time.monotonic() >= deadline:
            return row["file"], "Timed out waiting for the judge."
        await asyncio.sleep(0.05)
    return row["file"], None


async def finish_score(
    folder: Path,
    versions: list[Row],
    data: bytes,
    source: str,
    details: Row,
    judge: JudgeEndpoint,
    deadline: float,
    pending: str | None,
    failure: str | None,
) -> None:
    """Called only after the gate has exited. Never change the saved decision."""
    row = next((r for r in versions if r["file"] == source), None)
    if row is None:
        # The final file or scan fallback is not a passing proposal.
        row = {
            "order": len(versions) + 1,
            "time": time.time(),
            "file": "room.glb",
            "proposal": "room.glb",
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": source,
            "kept": False,
            "solid": "failed",
            "judge": "not scored",
            "warnings": [],
            **{key: details[key] for key in REPORT_FIELDS},
        }
        versions.append(row)
    if "score" in row:
        if source != pending:
            return
    else:
        reason = row.get("unscoredReason") or (failure if source == pending else None)
        if not reason and judge[1]() is not None:
            reason = "Judge stopped before returning a score."
        if not reason:
            try:
                reply = await wait_for(late_request(judge[0], data), deadline - time.monotonic())
                if "error" in reply:
                    reason = "Judge refused the room."
                else:
                    row.update(verdict(reply))
            except TimeoutError:
                reason = "Timed out waiting for the judge."
            except (OSError, ValueError, KeyError):
                reason = "Judge stopped before returning a score."
        if reason:
            row["unscoredReason"] = details["unscoredReason"] = reason
    if "score" in row:
        row["scoredLate"] = details["scoredLate"] = True
    write_journal(folder, versions)


async def run(
    room: Path,
    route: Route,
    *,
    minutes: float = DEFAULT_MINUTES,
    out: Path = Path("runs"),
    without_drafts: bool = False,
    guided: bool = False,
    solid: bool | None = None,
) -> tuple[Path, Row]:
    solid = use_solid(route, guided, without_drafts, solid)
    if guided:
        check_guided(route, without_drafts)
    if not math.isfinite(minutes * 60) or minutes <= 0:
        raise ValueError("minutes must be positive and finite")
    if not room.is_dir():
        raise ValueError("room directory missing")
    login = sandbox.Claude.installed()
    login.require_lifetime(minutes)
    with TemporaryDirectory() as scratch:
        dest = Path(scratch) / "job"
        job = await stage(room, dest, route, without_drafts=without_drafts, guided=guided)
        out.mkdir(parents=True, exist_ok=True)
        folder = out / f"{route}-{uuid.uuid4().hex}"
        folder.mkdir(mode=0o700)
        (dest / "logs").mkdir()
        with ExitStack() as services:
            endpoint = None
            if minutes * 60 < MIN_ROUND:
                code, seconds, progress = 0, 0.0, Progress(stop=Stop.TOO_LITTLE_TIME)
            else:
                endpoint = services.enter_context(
                    monitored_judge(job.judge, None if solid else folder, solid=solid)
                )
                with ExitStack() as gates:
                    gate = (
                        gates.enter_context(
                            service("gate", folder, dest / "cache", endpoint[0], job.training)
                        )
                        if solid
                        else None
                    )
                    async with egress.proxy() as proxy:
                        login.require_lifetime(minutes)
                        code, seconds, progress = await execute(
                            job, login, endpoint, proxy, minutes, guided=guided, gate=gate
                        )
                    if gate:
                        deadline = time.monotonic() + LATE_SECONDS
                        pending, failure = await drain_gate(
                            folder, dest / "cache", gate, endpoint, deadline
                        )
                if not solid:
                    services.close()
            versions = records(folder / "proposals.jsonl")
            logs = tool_calls(dest / "logs/tools.jsonl")
            data, source, last, details = select(job, versions, folder, solid=solid)
            checkpoint = archived(folder, versions, data)
            if solid and endpoint:
                await finish_score(
                    folder, versions, data, source, details, endpoint, deadline, pending, failure
                )
        info: Row = {
            "route": route,
            "model": MODEL,
            "effort": "high",
            "minutes": minutes,
            "withoutDrafts": without_drafts,
            "guided": guided,
            **outcome(progress, code, source),
            "lastValid": last is not None,
            "lastIdentical": last == data if last is not None else None,
            "saved": source,
            **details,
        }
        choices = None
        if guided:
            info["choices"], choices = read_choices(job.work / "choices.jsonl")
        write_room(
            folder,
            data,
            seconds=seconds,
            log=logs,
            versions=versions,
            run=info,
            checkpoint=checkpoint,
            solid=solid,
        )
        if choices is not None:
            atomic(folder / "choices.jsonl", choices)
        if last is not None:
            link = folder / "room.glb" if data == last else archived(folder, versions, last)
            atomic(folder / "last.glb", last, link=link)
        return folder, info


def main() -> int:
    parser = argparse.ArgumentParser(prog="runner")
    parser.add_argument("--route", required=True, choices=["A", "C"])
    parser.add_argument("room", type=Path)
    parser.add_argument("--minutes", type=float, default=DEFAULT_MINUTES)
    parser.add_argument("--out", type=Path, default=Path("runs"), help="parent of new run folder")
    parser.add_argument("--without-drafts", action="store_true")
    parser.add_argument("--guided", action="store_true", help="guide route C with drafts")
    parser.add_argument("--solid", action=argparse.BooleanOptionalAction)
    args = parser.parse_args()
    try:
        folder, info = asyncio.run(
            run(
                args.room,
                args.route,
                minutes=args.minutes,
                out=args.out,
                without_drafts=args.without_drafts,
                guided=args.guided,
                solid=args.solid,
            )
        )
    except RUN_ERRORS as exc:
        print(f"runner: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(folder), **info}))
    if info.get("solid") == "failed":
        print("solid: failed", file=sys.stderr)
    if info["failureReason"] is not None:
        print(
            "Builder did not finish successfully. Inspect run metadata before using the saved room.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
