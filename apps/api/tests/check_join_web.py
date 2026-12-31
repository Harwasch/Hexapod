"""Run the joined screen checks only on copies in PIECE, from apps/api."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))

from tests.check_account_rules import mutate
from tests.check_signin_rules import Rule, copy_client


def rules() -> list[Rule]:
    return [json.loads(row) for row in Path("tests/join_web_rules.jsonl").read_text().splitlines()]


def run() -> None:
    selected = set(sys.argv[1:])
    rows = [row for row in rules() if not selected or row["id"] in selected]
    if not rows or (selected and len(rows) != len(selected)):
        raise SystemExit("Unknown check")
    with tempfile.TemporaryDirectory(dir=os.environ["PIECE"]) as folder:
        root = Path(folder)
        web = copy_client(root, True)
        data = root / "tools/captures/data"
        data.mkdir(parents=True)
        shutil.copy("../../tools/captures/data/categories.json", data)

        def cases(files: set[str]) -> tuple[int, str]:
            result = subprocess.run(
                [str(web / "node_modules/.bin/vitest"), "run", "--maxWorkers=1", *sorted(files)],
                cwd=web,
                env={**os.environ, "NO_COLOR": "1"},
                text=True,
                capture_output=True,
            )
            return result.returncode, result.stdout + result.stderr

        if cases({row["file"] for row in rows})[0]:
            raise SystemExit("Web baseline failed")
        failed = False
        for row in rows:
            path = web / Path(row["path"]).relative_to("../web")
            original = path.read_text()
            try:
                path.write_text(mutate(row, original))
                status, output = cases({row["file"]})
            finally:
                path.write_text(original)
            # Vitest prints each enclosing describe block between the file and case.
            expected = re.escape(row["file"]) + r" > (?:[^\n]+ > )*" + re.escape(row["test"]) + r"$"
            caught = (
                status == 1 and re.search(r"FAIL\s+" + expected, output, re.MULTILINE) is not None
            )
            failed |= not caught
            verdict = "caught" if caught else "CHECK"
            sys.stdout.write(f"{row['id']} {verdict} {row['test']}\n")
            sys.stdout.flush()
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    run()
