"""Loopback HTTPS proxy plumbing inside the isolated network namespace."""

import asyncio
import sys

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


async def launch(command: list[str]) -> int:
    async with await asyncio.start_server(forward, "127.0.0.1", 8080):
        child = await asyncio.create_subprocess_exec(*command)
        return await child.wait()


if __name__ == "__main__":
    sys.exit(asyncio.run(launch(sys.argv[1:])))
