"""Exercise single-rule changes only on disposable local copies. See SIGN_IN_RULES.md."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))

from tests import check_account_rules as core

Rule = dict[str, Any]


def rules() -> list[Rule]:
    return [json.loads(line) for line in Path("tests/signin_rules.jsonl").read_text().splitlines()]


def copy_client(root: Path, web: bool) -> Path:
    """Copy source and tests only. Share installed, immutable dependencies."""
    target = root / "apps" / ("web" if web else "auth")
    source = Path("..") / target.name
    target.mkdir(parents=True)
    shutil.copytree(
        "../../scripts/test_loopback",
        root / "scripts/test_loopback",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (target / "node_modules").symlink_to(
        (source / "node_modules").resolve(), target_is_directory=True
    )
    patterns = ["package.json"]
    if web:
        # The off-path comparison imports the real scene client, including its dynamic imports.
        patterns.extend(
            ["vitest.*.ts", "src/**/*.ts", "src/**/*.tsx", "src/**/*.css", "src/**/*.json"]
        )
    else:
        patterns.extend(
            ["*.mjs", "bootstrap.sql", "test/local.mjs", "test/*.test.mjs", "sql/*.sql"]
        )
        for name in ["package.json", "wrangler.toml"]:
            shutil.copy(Path("../..") / name, root / name)
        for route in ["neon-auth", "r2"]:
            shutil.copytree(Path("../../functions") / route, root / "functions" / route)
    for pattern in patterns:
        for path in source.glob(pattern):
            out = target / path.relative_to(source)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, out)
    return target


def clients(listing: list[Rule], web: bool) -> None:
    with tempfile.TemporaryDirectory(dir=os.environ["PIECE"]) as folder:
        target = copy_client(Path(folder), web)

        def cases() -> tuple[int, str]:
            command = (
                [
                    str((target / "node_modules/.bin/vitest").resolve()),
                    "run",
                    "--maxWorkers=1",
                    "src/account/signIn.test.ts",
                ]
                if web
                else [
                    "node",
                    "--import",
                    "../../scripts/test_loopback/network.mjs",
                    "--test",
                    "--test-concurrency=1",
                    *sorted(str(p.relative_to(target)) for p in target.glob("test/*.test.mjs")),
                ]
            )
            result = subprocess.run(
                command,
                cwd=target,
                capture_output=True,
                text=True,
                env={**os.environ, "NO_COLOR": "1"},
            )
            return result.returncode, result.stdout + result.stderr

        if cases()[0] != 0:
            raise SystemExit("Client baseline failed")
        for rule in listing:
            path = target / Path(rule["path"]).relative_to("..", target.name)
            src = path.read_text()
            try:
                path.write_text(core.mutate(rule, src))
                status, log = cases()
            finally:
                path.write_text(src)
            expected = re.escape(rule["test"])
            pattern = rf"FAIL [^\n]*{expected}" if web else rf"not ok \d+ - {expected}(?:\n|$)"
            if status != 1 or not re.search(pattern, log):
                raise SystemExit(f"Check {rule['id']}")
            sys.stdout.write(f"{rule['id']} caught {rule['test']}\n")
            sys.stdout.flush()


def flows(listing: list[Rule]) -> None:
    """Use an empty local template. Each child gets a fresh database and the same port in turn."""
    from urllib.parse import urlsplit
    from uuid import uuid4

    import psycopg
    from psycopg import sql

    url = urlsplit(os.environ["AUTH_TEST_DATABASE_URL"])
    if (
        url.hostname != "127.0.0.1"
        or not url.path.startswith("/signin_test_")
        or url.query
        or url.fragment
    ):
        raise ValueError("Use a disposable local template")
    with tempfile.TemporaryDirectory(dir=os.environ["PIECE"]) as folder:
        target = copy_client(Path(folder), False)
        (target.parent / "api").symlink_to(Path.cwd(), target_is_directory=True)
        for fixture in Path("../auth/test").iterdir():
            if fixture.suffix in {".mjs", ".py"}:
                shutil.copy(fixture, target / "test" / fixture.name)
        admin = url._replace(path="/postgres")
        with psycopg.connect(admin.geturl(), autocommit=True) as db:
            for row in listing:
                path = target / Path(row["path"]).relative_to("..", "auth")
                src = path.read_text()
                changed = core.mutate(row, src)
                name = "signin_test_" + uuid4().hex
                db.execute(
                    sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                        sql.Identifier(name), sql.Identifier(url.path[1:])
                    )
                )
                try:
                    path.write_text(changed)
                    result = subprocess.run(
                        ["node", "test/integration.mjs", "node"],
                        cwd=target,
                        env={
                            **os.environ,
                            "AUTH_TEST_DATABASE_URL": url._replace(path="/" + name).geturl(),
                        },
                        capture_output=True,
                        text=True,
                    )
                finally:
                    path.write_text(src)
                    db.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
                expected = "FAIL " + row["test"] + " "
                if (
                    result.returncode != 1
                    or "TOTAL " not in result.stdout
                    or not any(line.startswith(expected) for line in result.stdout.splitlines())
                ):
                    raise SystemExit(f"Check {row['id']}")
                sys.stdout.write(f"{row['id']} caught {row['test']}\n")
                sys.stdout.flush()


def select_rules(listing: list[Rule], args: set[str]) -> list[Rule]:
    phases = args & {"--before-service", "--with-service"}
    if len(phases) > 1:
        raise ValueError("Select one database phase")
    wanted = args - phases
    if wanted:
        listing = [row for row in listing if row["id"] in wanted]
        if len(listing) != len(wanted):
            raise ValueError("Unknown rule")
    if phases:
        api = "--before-service" in phases
        listing = [row for row in listing if row["id"].startswith("P") == api]
    return listing


def run() -> None:
    args = set(sys.argv[1:])
    if "--list" in args:
        for row in select_rules(rules(), args - {"--list"}):
            sys.stdout.write(f"{row['id']} {row['rule']} → {row['test']}\n")
        return
    listing = select_rules(rules(), args)
    for prefix in ["P", "D", "J", "W", "F"]:
        group = [row for row in listing if row["id"].startswith(prefix)]
        if not group:
            continue
        if prefix == "P":
            with (
                patch.object(core, "rules", return_value=group),
                patch.object(sys, "argv", [sys.argv[0]]),
            ):
                core.run()
        elif prefix == "F":
            flows(group)
        elif prefix == "D":
            from tests.signin_database import database_authority

            database_authority(group)
        else:
            clients(group, prefix == "W")


if __name__ == "__main__":
    run()
