"""Loopback HTTPS proxy plumbing inside the isolated network namespace."""

import asyncio
import os
import signal
import sys
import time
from asyncio import wait_for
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


async def supervise(command: list[str], deadline: float) -> int:
    """Interrupt Claude just before the hard stop so it can flush its last write."""
    if time.monotonic() >= deadline:
        return 124
    try:
        child = await asyncio.create_subprocess_exec(*command)
    except OSError:
        return 126
    remaining = deadline - time.monotonic()
    try:
        code = await wait_for(child.wait(), remaining - min(1.0, remaining / 10))
    except TimeoutError:
        if child.returncode is None:
            child.send_signal(signal.SIGINT)
        try:
            await wait_for(child.wait(), deadline - time.monotonic())
        except TimeoutError:
            child.kill()
            await child.wait()
        return 124
    # Preserve wait status across the unsigned process-exit boundary. Markers
    # contain no session content and disappear with the scratch workspace.
    if code < 0:
        Path(".builder-signal").touch(exist_ok=False)
        return 128 - code
    if code:
        Path(".builder-exit").touch(exist_ok=False)
    return code


async def launch(command: list[str]) -> int:
    async with await asyncio.start_server(forward, "127.0.0.1", 8080):
        if "ROOM_DEADLINE" in os.environ:
            return await supervise(command, float(os.environ["ROOM_DEADLINE"]))
        child = await asyncio.create_subprocess_exec(*command)
        return await child.wait()


if __name__ == "__main__":
    sys.exit(asyncio.run(launch(sys.argv[1:])))
