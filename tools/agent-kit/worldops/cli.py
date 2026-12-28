"""worldops command line."""

import argparse
import json
import os
import struct
import sys
from typing import Never

import httpx

from worldops.check import check
from worldops.client import KitError, Place, Row
from worldops.save import save
from worldops.scene import candidate
from worldops.training import pull


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise KitError("Invalid arguments. See worldops --help.")


def run(argv: list[str] | None) -> Row:
    parser = Parser(prog="worldops", allow_abbrev=False)
    parser.add_argument("--verbose", action="store_true", help="show tool names on stderr")
    parser.add_argument(
        "command", choices=["pull", "check", "propose", "feedback", "log", "save", "status"]
    )
    parser.add_argument("note", nargs="?")
    args = parser.parse_intermixed_args(argv)
    if args.command == "log":
        if not args.note or not args.note.strip() or len(args.note) > 160:
            raise KitError("log needs a note of 1–160 characters")
    elif args.note is not None:
        raise KitError("Only log takes a note")
    if args.command == "check":
        return check()
    with httpx.Client(timeout=60, trust_env=False) as http:
        api = Place(http, args.verbose)
        match args.command:
            case "pull":
                return pull(api)
            case "save":
                return save(api)
            case "status":
                return api.status()
            case "feedback":
                return api.call("get_feedback")
            case "log":
                return api.call("log_step", note=args.note)
            case "propose":
                objects = candidate()
                result = api.call("propose_model", objects=objects)
                return {
                    "objects": [
                        {"id": o["key"], "base64Bytes": len(o["meshBase64"] or "")} for o in objects
                    ],
                    **{
                        k: result[k]
                        for k in (
                            "committed",
                            "version",
                            "reason",
                            "before",
                            "score",
                            "comparison",
                            "costCents",
                            "judgeRun",
                            "warnings",
                        )
                        if k in result
                    },
                }
    raise KitError("Unknown command")


def main(argv: list[str] | None = None) -> int:
    key = os.getenv("WORLDOPS_PLACE_KEY", "")
    try:
        message = json.dumps(run(argv), allow_nan=False)
        code = 0
    except KitError as exc:
        message, code = str(exc), 1
    except (httpx.HTTPError, httpx.InvalidURL):
        message, code = "Request failed. Check the connection and status.", 1
    except (
        struct.error,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
    ):
        message, code = "Invalid response or work files.", 1
    if key:
        message = message.replace(key, "[redacted]")
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
