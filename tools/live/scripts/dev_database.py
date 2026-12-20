"""Invoked with the API interpreter, which owns the Postgres dependency."""

import os
import sys
from uuid import UUID

import psycopg

BASE = "postgresql://postgres@127.0.0.1:55441/"


def name() -> str:
    port = os.getenv("LIVE_DB_PORT")
    return "twin_live_dev" if not port else f"twin_live_dev_{int(port)}"


def prepare() -> None:
    with psycopg.connect(BASE + "postgres", autocommit=True) as db:
        try:
            db.execute(psycopg.sql.SQL("CREATE DATABASE {}").format(psycopg.sql.Identifier(name())))
        except psycopg.errors.DuplicateDatabase:
            pass


def cleanup(scene: UUID) -> None:
    with psycopg.connect(BASE + name()) as db:
        db.execute("DELETE FROM scenes WHERE id = %s", (scene,))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        prepare()
    else:
        cleanup(UUID(sys.argv[1]))
