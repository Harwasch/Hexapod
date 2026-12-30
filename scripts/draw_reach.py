"""Can the live services' Modal login use the WorldVerse app and its photo inbox?

Looks both up, then writes, reads and deletes one made-up file. Starts no GPU. Prints no
login and no provider message: these logs are public.
"""

from __future__ import annotations

import io
import os
import sys
from uuid import uuid4

import modal

APP = "worldops-draw-worldverse"


def main() -> int:
    failed = 0
    client = modal.Client.from_credentials(
        os.environ["MODAL_TOKEN_ID"], os.environ["MODAL_TOKEN_SECRET"]
    )
    folder, body = uuid4().hex, b"reach check"
    inbox = modal.Volume.from_name(f"{APP}-inbox", client=client, version=2)

    def write() -> None:
        with inbox.batch_upload() as batch:
            batch.put_file(io.BytesIO(body), f"/{folder}/check")

    def read() -> None:
        if b"".join(inbox.read_file(f"/{folder}/check")) != body:
            raise ValueError

    def gone() -> None:
        inbox.remove_file(f"/{folder}", recursive=True)
        if any(entry.path.strip("/") == folder for entry in inbox.listdir("/")):
            raise ValueError

    for name, step in (
        ("WorldVerse app found", modal.Cls.from_name(APP, "WorldVerse", client=client).hydrate),
        (
            "live vision app found",
            modal.Cls.from_name("worldops-live-vision", "Vision", client=client).hydrate,
        ),
        ("inbox accepts a file", write),
        ("inbox gives it back", read),
        ("inbox deletes it", gone),
    ):
        try:
            step()
            print(f"PASS {name}")
        except Exception as error:  # noqa: BLE001 - only the type is safe to print
            failed += 1
            print(f"FAIL {name}: {type(error).__name__}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
