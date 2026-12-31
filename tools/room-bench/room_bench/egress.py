"""Optional host-side CONNECT proxy. No general DNS or IP interface for the builder."""

import asyncio
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .bridge import tunnel

HOST = "api.anthropic.com"


async def hello(reader: asyncio.StreamReader) -> bytes:
    """Check SNI too, in case the approved address is on a shared TLS frontend.

    Let OpenSSL parse a copy of ClientHello. No certificate, key or TLS termination.
    """
    names = []
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.sni_callback = lambda conn, name, context: names.append(name)
    incoming = ssl.MemoryBIO()
    probe = ctx.wrap_bio(incoming, ssl.MemoryBIO(), server_side=True)
    data = bytearray()
    while len(data) < 65536:
        chunk = await reader.read(16384)
        if not chunk:
            break
        data.extend(chunk)
        incoming.write(chunk)
        try:
            probe.do_handshake()
        except ssl.SSLWantReadError:
            continue
        except ssl.SSLError:
            # Expected after the server-name callback, since we have no cert.
            if names == [HOST]:
                return bytes(data)
        break
    raise ValueError("expected Anthropic TLS")


async def connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        async with asyncio.timeout(20):
            headers = await reader.readuntil(b"\r\n\r\n")
            if headers.split(b"\r\n", 1)[0] not in (
                b"CONNECT api.anthropic.com:443 HTTP/1.1",
                b"CONNECT api.anthropic.com:443 HTTP/1.0",
            ):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            initial = await hello(reader)
            upstream = await asyncio.open_connection(HOST, 443)
            upstream[1].write(initial)
        await tunnel((reader, writer), upstream)
    except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()


@asynccontextmanager
async def proxy() -> AsyncIterator[Path]:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "https.sock"
        async with await asyncio.start_unix_server(connect, path):
            yield path
