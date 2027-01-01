"""Loopback HTTPS proxy plumbing inside the isolated network namespace."""

import asyncio
import os
import signal
import sys
import time
from asyncio import sleep, wait_for
from enum import StrEnum
from pathlib import Path

Peer = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def tunnel(left: Peer, right: Peer) -> None:
    async def copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
        writer.write_eof()

    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(copy(left[0], right[1]))
            tasks.create_task(copy(right[0], left[1]))
    except* OSError:
        pass
    finally:
        right[1].close()
        left[1].close()


async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await tunnel((reader, writer), await asyncio.open_unix_connection("/run/https.sock"))


MIN_ROUND = 180
RETRY_DELAY = 60
MAX_RETRIES = 3


class Stop(StrEnum):
    DEADLINE = "deadline"
    TOO_LITTLE_TIME = "insufficient-time"
    SHORT = "short-rounds"
    RETRIES = "retry-limit"
    LAUNCH = "launch-failed"
    SANDBOX = "sandbox-failure"
    JUDGE = "judge-failure"
    GATE = "gate-failure"


def finish(reason: Stop, code: int) -> int:
    print("stop", reason, flush=True)
    return 128 - code if code < 0 else code


def follow_up(
    command: list[str], remaining: float, *, resume: bool, guided: bool = False
) -> list[str]:
    prompt = (
        f"{remaining / 60:.2f} minutes remain. Compare the current model with the training "
        "photos, find the worst mismatch, and improve it. Keep /room/room.glb valid."
    )
    if guided:
        prompt += (
            " Before your last proposal, run overlaps --fix and physics on the whole room."
            " Keep /room/choices.jsonl up to date."
        )
    args = command.copy()
    index = args.index("-p") + 1
    if resume:
        args[index] = prompt
        args.append("--continue")
    else:
        # Safe mode may leave no conversation to resume. Supply the original
        # constraints and tool descriptions along with the current time budget.
        args[index] += "\nContinue from the files in /room. " + prompt
    return args


async def supervise(command: list[str], deadline: float) -> int:
    """Run all rounds inside this namespace, with one monotonic cutoff."""
    # Consume the runner's flag once, before launching any builder process.
    guided = command[0] == "--guided"
    if guided:
        command = command[1:]
    short = failures = 0
    code = 0
    first = True
    while True:
        start = time.monotonic()
        remaining = deadline - start
        if remaining <= 0:
            return finish(Stop.DEADLINE, 124)
        if remaining < MIN_ROUND:
            return finish(Stop.TOO_LITTLE_TIME, code)
        args = command
        if not first:
            # Look only for a session file in this sandbox's private home.
            # No transcript contents or filenames enter the host status pipe.
            projects = Path.home() / ".claude/projects"
            resume = any(projects.glob("*/*.jsonl"))
            args = follow_up(command, remaining, resume=resume, guided=guided)
        first = False
        try:
            # Only the bridge writes status to the host. Never pipe Claude's
            # stdout or stderr, even for a failed launch or a resumed session.
            child = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
        except OSError:
            return finish(Stop.LAUNCH, 126)
        print("start", start, flush=True)
        timed_out = False
        try:
            code = await wait_for(child.wait(), deadline - time.monotonic() - 1)
        except TimeoutError:
            timed_out = True
            if child.returncode is None:
                child.send_signal(signal.SIGINT)
            try:
                code = await wait_for(child.wait(), deadline - time.monotonic())
            except TimeoutError:
                child.kill()
                code = await child.wait()
        end = time.monotonic()
        seconds = end - start
        print("end", seconds, code, flush=True)
        if timed_out or end >= deadline:
            return finish(Stop.DEADLINE, 124)
        short = short + 1 if seconds < 60 else 0
        if short == 3:
            return finish(Stop.SHORT, code)
        if code == 0:
            failures = 0
            continue

        failures += 1
        if failures > MAX_RETRIES:
            return finish(Stop.RETRIES, code)
        if deadline - end < RETRY_DELAY + MIN_ROUND:
            return finish(Stop.TOO_LITTLE_TIME, code)
        await sleep(RETRY_DELAY)


async def launch(command: list[str]) -> int:
    async with await asyncio.start_server(forward, "127.0.0.1", 8080):
        if "ROOM_DEADLINE" in os.environ:
            return await supervise(command, float(os.environ["ROOM_DEADLINE"]))
        child = await asyncio.create_subprocess_exec(*command)
        return await child.wait()


if __name__ == "__main__":
    sys.exit(asyncio.run(launch(sys.argv[1:])))
