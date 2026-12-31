"""Delete one scan request with its video, when the person who sent it asks.

    python -m app.scripts.delete_request --request <uuid>           # dry run
    python -m app.scripts.delete_request --request <uuid> --apply   # deletes, no undo

The files go first and are looked up again before the row goes, so a failure leaves a request
that can be deleted by the same run. Daily database backups hold the row until they age out;
the video is in none of them. It prints counts only: the workflow log is public.
"""

import argparse
import logging
import sys
from uuid import UUID

from sqlalchemy.orm import Session

from app.db import get_session_factory
from app.models.scan_request import ScanRequest
from app.storage import ObjectStorage, get_storage

#: The last line of a run that finished, for a caller over SSH.
DONE = "DELETE-REQUEST-OK"


def files(storage: ObjectStorage, key: UUID) -> list[str]:
    page = storage.list_objects(f"scan-requests/{key}/")
    if page.next_continuation_token:
        raise ValueError("more files than one request can have")
    return [item.key for item in page.objects]


def remove(db: Session, storage: ObjectStorage, key: UUID, *, apply: bool = False) -> int:
    """How many files went, or would go, with the request."""
    row = db.get(ScanRequest, key, with_for_update=apply)
    if row is None:
        raise ValueError("no such request")
    if row.video_upload_id:
        raise ValueError("its video is still being sent")
    found = files(storage, key)
    if apply:
        for name in found:
            storage.delete_object(name)
        if files(storage, key):
            raise ValueError("a file is still there")
        db.delete(row)
        db.commit()
    return len(found)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.delete_request")
    parser.add_argument("--request", action="append", type=UUID, required=True)
    parser.add_argument("--apply", action="store_true", help="delete it; there is no undo")
    args = parser.parse_args(argv)
    if len(args.request) != 1:
        parser.error("one request at a time")
    logging.disable()
    with get_session_factory()() as db:
        try:
            count = remove(db, get_storage(), args.request[0], apply=args.apply)
        except Exception as error:
            # A database error quotes the row, and so a name and an email address.
            db.rollback()
            known = type(error) is ValueError
            sys.stdout.write(f"failed, {error if known else type(error).__name__}\n")
            raise SystemExit(1) from None
    done = "deleted" if args.apply else "would delete"
    sys.stdout.write(f"{done} 1 request and {count} files\n{DONE}\n")


if __name__ == "__main__":
    main()
