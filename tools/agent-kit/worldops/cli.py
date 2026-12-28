"""worldops command line."""

from __future__ import annotations

import argparse
import json
import os
import ssl
import struct
import sys
from typing import TYPE_CHECKING, Never

if TYPE_CHECKING:
    from worldops.client import Row


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ValueError("Invalid arguments. See worldops --help.")


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = Parser(prog="worldops", allow_abbrev=False)
    parser.add_argument("--verbose", action="store_true", help="show tool names on stderr")
    parser.add_argument(
        "command", choices=["pull", "check", "propose", "feedback", "log", "save", "status"]
    )
    parser.add_argument("note", nargs="?")
    parser.add_argument(
        "--replace", action="store_true", help="pull only: overwrite local model edits"
    )
    args = parser.parse_intermixed_args(argv)
    if args.replace and args.command != "pull":
        raise ValueError("--replace is only valid for pull")
    if args.command == "log":
        if not args.note or not args.note.strip() or len(args.note) > 160:
            raise ValueError("log needs a note of 1–160 characters")
    elif args.note is not None:
        raise ValueError("Only log takes a note")
    return args


def run(args: argparse.Namespace) -> Row:
    import httpx

    from worldops.check import check
    from worldops.client import KitError, Place
    from worldops.save import save
    from worldops.scene import candidate
    from worldops.training import pull

    if args.command == "check":
        return check()
    # HTTPX uses proxy settings but only consults .netrc with explicit NetRCAuth.
    bundle = os.getenv("SSL_CERT_FILE") or os.getenv("REQUESTS_CA_BUNDLE")
    verify = ssl.create_default_context(cafile=bundle) if bundle else True
    with httpx.Client(timeout=60, trust_env=True, auth=None, verify=verify) as http:
        api = Place(http, args.verbose)
        match args.command:
            case "pull":
                return pull(api, replace=args.replace)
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
    try:
        args = parse(argv)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    import httpx

    from worldops.client import KitError

    key = os.getenv("WORLDOPS_PLACE_KEY", "")
    try:
        message = json.dumps(run(args), allow_nan=False)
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
