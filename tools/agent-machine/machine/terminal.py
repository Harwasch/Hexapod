"""A single interactive shell. Only the browser receives bytes from the PTY."""

import asyncio
import codecs
import json
import os
import pwd
import termios
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from aiohttp import WSMsgType, web

from machine.lifetime import Lifetime, PlanLimit
from machine.work import WORK, shell_environment

HERE = Path(__file__).parent
XTERM = Path("/opt/term/node_modules/@xterm")
ASSETS = {
    "/": HERE / "index.html",
    "/terminal.js": HERE / "terminal.js",
    "/xterm.js": XTERM / "xterm/lib/xterm.js",
    "/xterm.css": XTERM / "xterm/css/xterm.css",
    "/fit.js": XTERM / "addon-fit/lib/addon-fit.js",
}


def authorized(request: web.Request, run: str) -> bool:
    try:
        metadata = json.loads(request.headers["X-Verified-User-Data"])
        return bool(
            metadata["run"] == run and time.time() < metadata["expires"] <= time.time() + 90
        )
    except (KeyError, TypeError, ValueError):
        return False


async def ready(fd: int, *, writing: bool = False) -> None:
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    register = loop.add_writer if writing else loop.add_reader
    remove = loop.remove_writer if writing else loop.remove_reader
    register(fd, event.set)
    try:
        await event.wait()
    finally:
        remove(fd)


async def output(master: int, socket: web.WebSocketResponse, life: Lifetime) -> None:
    detector = PlanLimit()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    while True:
        await ready(master)
        data = os.read(master, 16384)
        if not data:
            return
        if detector.detected(decoder.decode(data)):
            life.stop("plan_limit")
        await socket.send_bytes(data)


async def keyboard(master: int, socket: web.WebSocketResponse, life: Lifetime) -> None:
    async for message in socket:
        if message.type == WSMsgType.BINARY:
            life.last_input = time.monotonic()
            data = memoryview(message.data)
            while data:
                await ready(master, writing=True)
                data = data[os.write(master, data) :]
        elif message.type == WSMsgType.TEXT:
            rows, cols = json.loads(message.data)
            if 0 < rows <= 1024 and 0 < cols <= 1024:
                termios.tcsetwinsize(master, (int(rows), int(cols)))


async def shell(socket: web.WebSocketResponse, life: Lifetime, kit: Mapping[str, str]) -> None:
    person = pwd.getpwnam("person")
    master, slave = os.openpty()
    try:
        os.set_blocking(master, False)
        termios.tcsetwinsize(master, (24, 80))
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/setsid",
            "--ctty",
            "/bin/bash",
            "--noprofile",
            "--norc",
            "-i",
            user=person.pw_uid,
            group=person.pw_gid,
            extra_groups=[],
            cwd=WORK,
            env=shell_environment(kit),
            stdin=slave,
            stdout=slave,
            stderr=slave,
        )
        os.close(slave)
        slave = -1
        streams = [
            asyncio.create_task(output(master, socket, life)),
            asyncio.create_task(keyboard(master, socket, life)),
            asyncio.create_task(life.ended.wait()),
        ]
        try:
            await asyncio.wait(streams, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in streams:
                task.cancel()
            await asyncio.gather(*streams, return_exceptions=True)
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            await process.wait()
    finally:
        os.close(master)
        if slave >= 0:
            os.close(slave)


def application(run: str, life: Lifetime, kit: Mapping[str, str]) -> web.Application:
    busy = False

    async def handle(request: web.Request) -> web.StreamResponse:
        nonlocal busy
        if life.ended.is_set() or not authorized(request, run):
            raise web.HTTPForbidden()
        if request.path in ASSETS:
            return web.FileResponse(
                ASSETS[request.path],
                headers={
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                    "Content-Security-Policy": (
                        "default-src 'none'; script-src 'self'; connect-src 'self'; "
                        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
                    ),
                },
            )
        if request.path != "/shell":
            raise web.HTTPNotFound()
        if request.headers.get("Origin") != f"https://{request.host}":
            raise web.HTTPForbidden()
        if busy:
            raise web.HTTPConflict()
        busy = True
        socket = web.WebSocketResponse(compress=False, max_msg_size=65536, timeout=2)
        try:
            await socket.prepare(request)
            await shell(socket, life, kit)
        finally:
            busy = False
            await socket.close()
        return socket

    app = web.Application()
    app.router.add_get("/{path:.*}", handle)
    return app
