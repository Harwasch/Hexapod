"""Host supervisor for a single local build. Never runs Claude outside bwrap."""

import argparse
import asyncio
import json
import math
import os
import signal
import sys
import time
import uuid
from asyncio import wait_for
from pathlib import Path
from tempfile import TemporaryDirectory

import trimesh

from . import egress, sandbox
from .inputs import Route, Session, local, prepare
from .judging import judging
from .model import Model, Row, binary_chunk, header, load_glb, pack_glb, write_room

MODEL = "claude-opus-5-6"
DEFAULT_MINUTES = 90.0
TOOLS = "Bash,Read,Write,Edit,Glob,Grep"
EXTRA = """
Additional tools
- fit NAME [--scale] aligns an object to depth.
- paint NAME bakes a texture and records unseen texels.
- overlaps [--fix] checks or repairs penetrations.
- physics builds convex collision children and runs gravity for three seconds.
All four accept --model INPUT.glb and --out NEW.glb.
"""


def invocation(route: Route, minutes: float) -> list[str]:
    prompt = f"""Rebuild this room as a physically accurate 3D scene.
You have {minutes:g} minutes from launch. Work in /room. Save a valid room.glb early,
then update it atomically as you improve it. The session stops at the deadline.
Use only /training/room.json, its listed JPEGs and axial uint16 mm depth (zero missing),
/training/scan.glb and any supplied drafts in /training/drafts. Poses are camera-to-world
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
proposal, otherwise your final room.glb. Keep improving until done or time expires.
"""
    if route == "C":
        prompt += EXTRA
    return [
        "claude",
        "-p",
        prompt,
        "--model",
        MODEL,
        "--effort",
        "high",
        "--safe-mode",
        "--no-session-persistence",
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
    try:
        load_glb(data, final=True).geometry()
        return data
    except ValueError:
        pass
    model = load_glb(data)
    doc = header(data)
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


def select(job: Session, versions: list[Row], fallback: bytes) -> tuple[bytes, str]:
    for row in reversed(versions):
        if row["kept"]:
            return local(job.judge, row["file"]).read_bytes(), row["file"]
    try:
        data = local(job.work, "room.glb").read_bytes()
        load_glb(data, final=True).geometry()
        return data, "room.glb"
    except Exception:  # noqa: BLE001 - an interrupted GLB may fail in any decoder.
        return fallback, "scan-fallback"


async def execute(
    job: Session, login: sandbox.Claude, judge: Path, proxy: Path, minutes: float
) -> tuple[int, float]:
    start = time.monotonic()
    deadline = start + minutes * 60
    command = sandbox.command(
        job,
        judge,
        invocation(job.route, minutes),
        https_socket=proxy,
        claude=login,
        deadline=deadline,
    )
    # Only the builder tool protocol is persisted. Never forward CLI diagnostics,
    # shell environment, chat content or login material to the host's logs.
    child = await asyncio.create_subprocess_exec(
        *command,
        cwd=job.work,
        env={},
        start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await wait_for(child.wait(), deadline - time.monotonic())
    except TimeoutError:
        code = 124
    finally:
        if child.returncode is None:
            # The bridge normally interrupts Claude first. Kill bwrap's supervisor
            # too if needed. --die-with-parent tears down the PID namespace.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await child.wait()
    return code, time.monotonic() - start


def outcome(work: Path, code: int, source: str) -> Row:
    """Only process status and fixed labels cross into the public report."""

    def marked(name: str) -> bool:
        path = work / name
        return not path.is_symlink() and path.is_file()

    exited = marked(".builder-exit")
    deadline = code == 124 and not exited
    sig = None
    reason = None
    if code < 0 or (code > 128 and marked(".builder-signal")):
        sig = -code if code < 0 else code - 128
        phase = "sandbox" if code < 0 else "builder"
        try:
            name = signal.Signals(sig).name
        except ValueError:  # Real-time signals may have no Python enum name.
            name = f"signal {sig}"
        reason = f"{phase} received {name} before deadline"
    elif code and exited:
        reason = f"builder exited {code} before deadline"
    elif code == 126:
        reason = "builder executable failed to start"
    elif code and not deadline:
        reason = f"sandbox startup exited {code} before builder launch"
    elif source == "scan-fallback":
        reason = (
            "no valid builder checkpoint at deadline"
            if deadline
            else "no valid builder checkpoint on exit"
        )
    return {"exitCode": code, "signal": sig, "deadline": deadline, "failureReason": reason}


async def run(
    room: Path,
    route: Route,
    *,
    minutes: float = DEFAULT_MINUTES,
    out: Path = Path("runs"),
    without_drafts: bool = False,
) -> tuple[Path, Row]:
    if not math.isfinite(minutes * 60) or minutes <= 0:
        raise ValueError("minutes must be positive and finite")
    if not room.is_dir():
        raise ValueError("room directory missing")
    login = sandbox.Claude.installed()
    login.require_lifetime(minutes)
    with TemporaryDirectory() as scratch:
        job = prepare(room, Path(scratch) / "job", route, without_drafts=without_drafts)
        backup = baseline((job.training / "scan.glb").read_bytes())
        load_glb(backup, final=True).geometry()
        out.mkdir(parents=True, exist_ok=True)
        folder = out / f"{route}-{uuid.uuid4().hex}"
        with judging(job.judge) as endpoint:
            async with egress.proxy() as proxy:
                # Staging and judge startup are outside the builder clock.
                login.require_lifetime(minutes)
                code, seconds = await execute(job, login, endpoint, proxy, minutes)
        versions = records(job.judge / "versions.jsonl")
        logs = records(job.work / "tools.jsonl")
        data, source = select(job, versions, backup)
        info: Row = {
            "route": route,
            "model": MODEL,
            "effort": "high",
            "minutes": minutes,
            "withoutDrafts": without_drafts,
            **outcome(job.work, code, source),
            "saved": source,
        }
        write_room(folder, data, seconds=seconds, log=logs, versions=versions, run=info)
        for row in versions:
            if row["kept"]:
                path = local(job.judge, row["file"])
                with (folder / path.name).open("xb") as target:
                    target.write(path.read_bytes())
        return folder, info


def main() -> int:
    parser = argparse.ArgumentParser(prog="runner")
    parser.add_argument("--route", required=True, choices=["A", "C"])
    parser.add_argument("room", type=Path)
    parser.add_argument("--minutes", type=float, default=DEFAULT_MINUTES)
    parser.add_argument("--out", type=Path, default=Path("runs"), help="parent of new run folder")
    parser.add_argument("--without-drafts", action="store_true")
    args = parser.parse_args()
    try:
        folder, info = asyncio.run(
            run(
                args.room,
                args.route,
                minutes=args.minutes,
                out=args.out,
                without_drafts=args.without_drafts,
            )
        )
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"runner: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(folder), **info}))
    if info["failureReason"] is not None:
        print(
            "Builder did not finish successfully. Inspect run metadata before using the saved room.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
