"""Builder commands restricted to staged training inputs."""

import argparse
import json
import os
import socket
import sys
import uuid
from pathlib import Path
from typing import Any

TRAINING = Path("/training")


def propose(endpoint: Path, data: bytes) -> dict[str, Any]:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(str(endpoint))
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as stream:
            reply = json.load(stream)
    if not isinstance(reply, dict) or "error" in reply:
        raise ValueError("proposal refused")
    return reply


def gate(
    sock: socket.socket, command: bytes, data: bytes, out: Path | None = None
) -> dict[str, Any]:
    sock.sendall(command + len(data).to_bytes(4))
    with sock.makefile("rb") as stream:
        first = stream.read(1)
        if first == b"+":
            sock.sendall(data)
            first = b""
        reply: dict[str, Any] = json.loads(first + stream.readline())
        if "error" in reply:
            raise ValueError("Solid check failed.")
        if out is not None:
            copy = stream.read()
            if len(copy) != reply.pop("bytes"):
                raise ValueError("Incomplete solid copy.")
            with out.open("xb") as target:
                target.write(copy)
        return reply


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    data = args.model.read_bytes()
    report: dict[str, Any] = {}
    solid = "ROOM_GATE" in os.environ
    if args.tool == "check":
        from .scores import check

        report = check(TRAINING, data, args.out, solid=solid)
    if not solid:
        return report if args.tool == "check" else propose(Path("/run/judge.sock"), data)
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            if args.tool == "check":
                sock.settimeout(60)
            sock.connect(os.environ["ROOM_GATE"])
            if args.tool == "solid":
                return gate(sock, b"T" if args.settle else b"S", data, args.out)
            if args.tool == "propose":
                return gate(sock, b"P", data)
            report.update(gate(sock, b"C", data))
    except (ValueError, OSError):
        if args.tool != "check":
            raise ValueError("Solid check failed.") from None
        report["solid"] = "Solid check unavailable."
        report["warnings"] = []
    return report


def log(entry: dict[str, Any]) -> None:
    path = Path(os.environ.get("ROOM_TOOL_LOG", "tools.jsonl"))
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("expected a local tool log")
    with path.open("a") as stream:
        print(json.dumps(entry, allow_nan=False), file=stream)


def main() -> int:
    parser = argparse.ArgumentParser(prog="room-bench")
    tools = parser.add_subparsers(dest="tool", required=True)
    check_parser = tools.add_parser("check")
    check_parser.add_argument("--out", type=Path, default=Path("checks"))
    common = [check_parser, tools.add_parser("propose")]
    if "ROOM_GATE" in os.environ:
        solid = tools.add_parser("solid")
        solid.add_argument("--out", type=Path, required=True)
        solid.add_argument("--settle", action="store_true")
        common.append(solid)
    for tool in common:
        tool.add_argument("model", type=Path, nargs="?", default=Path("room.glb"))
    if os.environ.get("ROOM_ROUTE") == "C":
        for name in ("fit", "paint", "overlaps", "physics"):
            editor = tools.add_parser(name)
            if name in ("fit", "paint"):
                editor.add_argument("name")
            if name == "overlaps":
                editor.add_argument("--fix", action="store_true")
            editor.add_argument("--model", type=Path, default=Path("room.glb"))
            editor.add_argument("--out", type=Path, default=Path(name + ".glb"))
            if name == "fit":
                editor.add_argument("--scale", action="store_true")
    args = parser.parse_args()
    entry: dict[str, Any] = {"tool": args.tool, "input": str(args.model), "cwd": os.getcwd()}
    if "ROOM_TOOL_LOG" in os.environ:
        entry["call"] = uuid.uuid4().hex
        log(dict(entry, unfinished=True))
    try:
        if args.tool in ("check", "propose", "solid"):
            report = evaluate(args)
        elif args.tool == "fit":
            from .editing import edit
            from .fit import fit

            report = edit(
                TRAINING,
                args.model,
                args.out,
                entry,
                {"name": args.name, "scale": args.scale},
                lambda data, cameras: fit(data, cameras, args.name, scale=args.scale),
            )
        elif args.tool == "paint":
            from .editing import edit
            from .paint import paint

            report = edit(
                TRAINING,
                args.model,
                args.out,
                entry,
                {"name": args.name},
                lambda data, cameras: paint(data, cameras, args.name),
            )
        elif args.tool == "overlaps":
            from .editing import edit
            from .overlaps import overlaps

            report = edit(
                TRAINING,
                args.model,
                args.out,
                entry,
                {"fix": args.fix},
                lambda data, cameras: overlaps(data, cameras, fix=args.fix),
            )
        else:
            from .editing import edit
            from .physics import physics

            report = edit(TRAINING, args.model, args.out, entry, {}, physics)

        entry.setdefault("result", report)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        entry["error"] = str(exc) if "before" in entry else "evaluation refused"
        print(
            json.dumps(
                {"error": str(exc), **({"warnings": []} if "ROOM_GATE" in os.environ else {})}
            )
        )
        return 1
    finally:
        log(entry)
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
