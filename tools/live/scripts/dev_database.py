"""Invoked with the API interpreter, which owns the Postgres dependency."""

import sys
from uuid import UUID

import psycopg

BASE = "postgresql://postgres@127.0.0.1:55441/"


def prepare() -> None:
    with psycopg.connect(BASE + "postgres", autocommit=True) as db:
        try:
            db.execute("CREATE DATABASE twin_live_dev")
        except psycopg.errors.DuplicateDatabase:
            pass


def cleanup(scene: UUID) -> None:
    with psycopg.connect(BASE + "twin_live_dev") as db:
        db.execute("DELETE FROM scenes WHERE id = %s", (scene,))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        prepare()
    else:
        cleanup(UUID(sys.argv[1]))
