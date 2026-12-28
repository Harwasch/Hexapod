"""A single interactive shell. Only the browser receives bytes from the PTY."""

import asyncio
import codecs
import errno
import json
import os
import pwd
import termios
import time
from collections.abc import AsyncIterator, Mapping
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


class Terminal:
    """One PTY per supervisor. Browsers own only their connection to it."""

    def __init__(self, life: Lifetime, kit: Mapping[str, str]) -> None:
        self.life = life
        self.kit = kit
        self.master = -1
        self.socket: web.WebSocketResponse | None = None
        self.reader: asyncio.Task[None] | None = None
        self.sending: asyncio.Task[None] | None = None
        self.detector = PlanLimit()

    async def shell(self, app: web.Application) -> AsyncIterator[None]:
        person = pwd.getpwnam("person")
        self.master, slave = os.openpty()
        try:
            os.set_blocking(self.master, False)
            termios.tcsetwinsize(self.master, (24, 80))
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
                env=shell_environment(self.kit),
                stdin=slave,
                stdout=slave,
                stderr=slave,
            )
            os.close(slave)
            slave = -1

            async def watch() -> None:
                await process.wait()
                self.life.stop("cancelled")

            watcher = asyncio.create_task(watch())
            drain = asyncio.create_task(self.output())
            try:
                yield
            finally:
                self.detach()
                drain.cancel()
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                await asyncio.gather(watcher, drain, return_exceptions=True)
        finally:
            os.close(self.master)
            if slave >= 0:
                os.close(slave)

    def detach(self) -> None:
        self.socket = None
        if self.reader:
            self.reader.cancel()
            self.reader = None
        if self.sending:
            self.sending.cancel()

    async def attach(self, socket: web.WebSocketResponse) -> None:
        self.detach()
        self.socket = socket
        self.reader = asyncio.create_task(self.keyboard(socket))
        try:
            await asyncio.gather(self.reader, return_exceptions=True)
        finally:
            if socket is self.socket:
                self.detach()

    async def forward(self, data: bytes) -> None:
        socket = self.socket
        if socket is None:
            return
        self.sending = asyncio.create_task(socket.send_bytes(data))
        try:
            # Detaching cancels this send. Cancelling the whole drain must still propagate.
            async with asyncio.timeout(2):
                (error,) = await asyncio.gather(self.sending, return_exceptions=True)
            if error is not None and socket is self.socket:
                self.detach()
        except TimeoutError:
            if socket is self.socket:
                self.detach()
        finally:
            self.sending = None

    async def output(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                await ready(self.master)
                data = os.read(self.master, 16384)
                if not data:
                    break
                self.life.last_activity = time.monotonic()
                if self.detector.detected(decoder.decode(data)):
                    self.life.plan_limit_at = self.life.last_activity
                await self.forward(data)
                del data
        except OSError as exc:
            # Linux reports EIO when the last slave descriptor closes.
            if exc.errno != errno.EIO:
                self.life.stop("machine_lost")
                return
        self.life.stop("cancelled")

    async def keyboard(self, socket: web.WebSocketResponse) -> None:
        first_size = True
        async for message in socket:
            if message.type == WSMsgType.BINARY and message.data:
                self.life.last_activity = time.monotonic()
                self.life.plan_limit_at = None
                self.detector = PlanLimit()
                data = memoryview(message.data)
                while data:
                    await ready(self.master, writing=True)
                    data = data[os.write(self.master, data) :]
            elif message.type == WSMsgType.TEXT:
                rows, cols = json.loads(message.data)
                if 0 < rows <= 1024 and 0 < cols <= 1024:
                    size = (int(rows), int(cols))
                    # A same-size reconnect still needs SIGWINCH to redraw the screen.
                    if first_size and termios.tcgetwinsize(self.master) == size:
                        termios.tcsetwinsize(self.master, (size[0] + 1, size[1]))
                    termios.tcsetwinsize(self.master, size)
                    first_size = False


def application(run: str, life: Lifetime, kit: Mapping[str, str]) -> web.Application:
    terminal = Terminal(life, kit)

    async def handle(request: web.Request) -> web.StreamResponse:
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
        socket = web.WebSocketResponse(compress=False, max_msg_size=65536, timeout=2)
        await socket.prepare(request)
        try:
            await terminal.attach(socket)
        finally:
            await socket.close()
        return socket

    async def shutdown(app: web.Application) -> None:
        terminal.detach()

    app = web.Application()
    app.cleanup_ctx.append(terminal.shell)
    app.on_shutdown.append(shutdown)
    app.router.add_get("/{path:.*}", handle)
    return app
