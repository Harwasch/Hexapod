"""Host-side solid checks. Clients supply only a command and GLB bytes."""

import json
import socket
import threading
import time
from contextlib import suppress
from pathlib import Path

from .archive import Archive
from .model import RoomError, Row, header, load_glb
from .solid import LIMITS, Result, check

MAX_UPLOAD = 192 << 20


def receive(conn: socket.socket, size: int) -> bytes:
    end = time.monotonic() + 60
    data = bytearray(size)
    offset = 0
    while offset < size:
        conn.settimeout(max(0.0, end - time.monotonic()))
        count = conn.recv_into(memoryview(data)[offset:])
        if not count:
            raise ConnectionError
        offset += count
    return bytes(data)


def inspect(data: bytes, cache: Path, history: set[str], command: bytes) -> Result:
    if command != b"C":
        with suppress(Exception):  # check() names whatever is wrong with the header.
            for node in header(data)["nodes"]:
                if (
                    "mesh" in node
                    and node.get("extras", {}).get("movable") is True
                    and isinstance(node.get("name"), str)
                ):
                    history.add(node["name"])
    try:
        result = check(
            data,
            cache,
            history=history,
            settle=command == b"T",
            whole=command == b"P",
            all_problems=True,
        )
        if result.passed and command == b"P":
            load_glb(result.data, final=True).geometry()
        json.dumps(result.problems, allow_nan=False)
        return result
    except Exception as exc:  # noqa: BLE001 - discard decoder details at the trust boundary.
        text = "Cannot test the GLB, check geometry and metadata"
        result = Result(data)
        result.issue("invalid", [], str(exc) if isinstance(exc, RoomError) else text, 1e6)
        return result


class Gate:
    def __init__(self, folder: Path, cache: Path, judge: Path):
        self.archive = Archive(folder)
        self.cache = cache
        self.judge = judge
        self.history: set[str] = set()
        self.lock = threading.Lock()

    def serve(self, listener: socket.socket) -> None:
        def listen() -> None:
            while True:
                conn, _ = listener.accept()
                self.handle(conn)

        for _ in range(3):
            threading.Thread(target=listen, daemon=True).start()
        print("ready", flush=True)
        listen()

    def handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(30)
            try:
                prefix = receive(conn, 5)
                command, length = prefix[:1], int.from_bytes(prefix[1:])
                if command not in (b"C", b"S", b"T", b"P") or length > MAX_UPLOAD:
                    raise ValueError
                # Admit only one upload. A training check never queues behind a build.
                if not self.lock.acquire(blocking=command != b"C"):
                    conn.sendall(b'{"solid":"Solid check busy."}\n')
                    return
                try:
                    conn.sendall(b"+")
                    reply, copy, row = self.evaluate(command, receive(conn, length))
                finally:
                    self.lock.release()
                if row is not None and row["kept"]:
                    reply.update(self.score(row))
                conn.settimeout(30)
                conn.sendall(json.dumps(reply, allow_nan=False).encode() + b"\n")
                if copy:
                    conn.sendall(copy)
            except Exception:  # noqa: BLE001 - keep connection failures private.
                with suppress(OSError):
                    conn.sendall(b'{"error":"Solid check failed."}\n')

    def evaluate(self, command: bytes, data: bytes) -> tuple[Row, bytes, Row | None]:
        row = None
        if command == b"P":
            row = self.archive.submit(
                data,
                solid="failed",
                problems=[{"kind": "interrupted", "text": "Solid check did not finish."}],
            )
        result = inspect(data, self.cache, self.history, command)
        if command == b"C":
            return {"solid": result.summary()}, b"", None
        report: Row = {
            "solid": "passed" if result.passed else "failed",
            "problems": result.problems,
            "gravity": result.gravity,
            "counts": result.counts,
            "fixedReasons": result.fixedReasons,
            "removed": result.removed,
        }
        if row is not None:
            self.archive.record(row, result.data if result.passed else None, **report)
        # The archive keeps every problem. The reply stays readable.
        report["problems"] = result.problems[: LIMITS.reports]
        report["omitted"] = len(result.problems) - len(report["problems"])
        if row is not None:
            return report, b"", row
        if command == b"T":
            report["moves"] = result.moves
        report["bytes"] = len(result.data)
        return report, result.data, None

    def ask(self, path: Path) -> Row:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(str(self.judge))
            with path.open("rb") as stream:
                sock.sendfile(stream)
            sock.shutdown(socket.SHUT_WR)
            with sock.makefile("rb") as source:
                reply: Row = json.load(source)
        return reply

    def score(self, row: Row) -> Row:
        # No model or check lock held while the scorer is rendering.
        reply = self.ask(self.archive.folder / row["file"])
        if "error" in reply:
            self.archive.record(row, judge="refused")
            return {"judge": "refused"}
        verdict = "accepted" if reply["kept"] else "refused"
        self.archive.record(
            row, judge=verdict, **{k: reply[k] for k in ("score", "before", "worst")}
        )
        if not reply["kept"] and any(
            value < reply["before"][key] if key == "psnr" else value > reply["before"][key]
            for key, value in reply["score"].items()
        ):
            reply["warning"] = "This version is now the saved room although its score is lower."
        return reply
