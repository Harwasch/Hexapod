"""Run the core rule-removal checker with the staff inventory."""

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
from tests.check_signin_rules import copy_client


def rules() -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path("tests/staff_rules.jsonl").read_text().splitlines()]


def web(items: list[dict[str, Any]]) -> None:
    with tempfile.TemporaryDirectory(dir=os.environ["PIECE"]) as temp:
        target = copy_client(Path(temp), True)
        data = Path(temp) / "tools/captures/data"
        data.mkdir(parents=True)
        shutil.copy("../../tools/captures/data/categories.json", data)

        def run() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    str(target / "node_modules/.bin/vitest"),
                    "run",
                    "--maxWorkers=1",
                    "src/admin/staff.test.tsx",
                ],
                env={**os.environ, "NO_COLOR": "1"},
                cwd=target,
                capture_output=True,
                text=True,
            )

        baseline = run()
        if baseline.returncode:
            (Path(os.environ["PIECE"]) / "staff-web.log").write_text(
                baseline.stdout + baseline.stderr
            )
            raise SystemExit("Staff web baseline failed")
        failed = False
        for item in items:
            path = target / Path(item["path"]).relative_to("../web")
            source = path.read_text()
            try:
                path.write_text(core.mutate(item, source))
                result = run()
            finally:
                path.write_text(source)
            log = result.stdout + result.stderr
            (Path(os.environ["PIECE"]) / f"rule-{item['id']}.log").write_text(log)
            caught = result.returncode == 1 and re.search(
                r"FAIL [^\n]*" + re.escape(item["test"]), log
            )
            failed |= not caught
            verdict = "caught" if caught else "CHECK"
            sys.stdout.write(f"{item['id']} {verdict} {item['test']}\n")
            sys.stdout.flush()
        if failed:
            raise SystemExit(1)


def main() -> None:
    args = set(sys.argv[1:])
    if args == {"--list"}:
        for row in rules():
            sys.stdout.write(f"{row['id']} {row['rule']} → {row['test']}\n")
        return
    selected = [row for row in rules() if not args or row["id"] in args]
    if args and len(selected) != len(args):
        raise ValueError("Unknown staff rule")
    browser = [r for r in selected if r["id"].startswith("W")]
    if browser:
        web(browser)
    python = [r for r in selected if r not in browser]
    if python:
        with (
            patch.dict(os.environ, {"STAFF_LOGIN": "false"}),
            patch.object(core, "rules", return_value=python),
            patch.object(sys, "argv", [sys.argv[0]]),
        ):
            core.run()


if __name__ == "__main__":
    main()
