"""Invoked with the API interpreter, which owns the Postgres dependency."""

import os
import sys
from uuid import UUID

import psycopg

NAME = os.environ.get("LIVE_DEV_DB", "twin_live_dev")

BASE = "postgresql://postgres@127.0.0.1:55441/"


def prepare() -> None:
    with psycopg.connect(BASE + "postgres", autocommit=True) as db:
        try:
            db.execute(psycopg.sql.SQL("CREATE DATABASE {}").format(psycopg.sql.Identifier(NAME)))
        except psycopg.errors.DuplicateDatabase:
            pass


def cleanup(scene: UUID) -> None:
    with psycopg.connect(BASE + NAME) as db:
        db.execute("DELETE FROM scenes WHERE id = %s", (scene,))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        prepare()
    else:
        cleanup(UUID(sys.argv[1]))
