"""The sandbox entrypoint runs the supervisor, never the person's agent."""

import asyncio
import logging
import os
import pwd
import resource
import shutil
import signal
import sys
import tempfile
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web

from machine.lifetime import Lifetime, beat, supervise
from machine.terminal import application
from machine.work import MAX_BYTES, WORK, prepare_home, restore


async def populate(client: ClientSession, url: str | None, uid: int, gid: int) -> None:
    if url:
        with tempfile.TemporaryFile() as archive:
            async with client.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError("Work unavailable")
                async for chunk in response.content.iter_chunked(65536):
                    if archive.tell() + len(chunk) > MAX_BYTES:
                        raise ValueError("Work archive too large")
                    archive.write(chunk)
            restore(archive)
    for name in ("CLAUDE.md", "AGENTS.md"):
        source = Path("/opt/kit") / name
        if source.is_file() and not (WORK / name).exists():
            shutil.copyfile(source, WORK / name)
    for path in WORK.rglob("*"):
        os.chown(path, uid, gid)


async def main(run: str, idle: int, age: int) -> None:
    life = Lifetime(idle, age)
    person = pwd.getpwnam("person")
    prepare_home(person.pw_uid, person.pw_gid)
    kit = {key: os.environ[key] for key in ("WORLDOPS_PLACE_KEY", "WORLDOPS_URL")}
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, life.stop, "cancelled")
    async with ClientSession(timeout=ClientTimeout(total=60)) as client:
        await populate(client, os.environ.pop("RESTORE_URL", None), person.pw_uid, person.pw_gid)
        runner = web.AppRunner(application(run, life, kit), access_log=None, shutdown_timeout=3)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", 8080).start()

        async def report(reason: str | None) -> bool:
            return await beat(client, kit, reason)

        await supervise(life, kit, report, runner.cleanup)


if __name__ == "__main__":
    # A protocol exception or crash dump can contain request or terminal bytes.
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with open(os.devnull, "wb") as sink:
        for fd in (1, 2):
            os.dup2(sink.fileno(), fd)
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3])))
