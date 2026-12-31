"""Keep the staff inventory, contract checklist and removal targets together."""

import re
from pathlib import Path

from tests.check_account_rules import mutate
from tests.check_staff_rules import rules
from tests.test_account_rules import functions


def test_staff_inventory() -> None:
    rows = rules()
    ids = {r["id"] for r in rows}
    assert len(ids) == len(rows)
    assert {f"S{i}" for i in range(121)} | {f"W{i}" for i in range(17)} <= ids
    listed: set[str] = set()
    doc = Path("../../docs/STAFF_RULES.md").read_text()
    for prefix, start, end in re.findall(r"\b([SW])(\d+)(?:\u2013[SW](\d+))?", doc):
        listed.update(f"{prefix}{i}" for i in range(int(start), int(end or start) + 1))
    assert ids == listed
    web = Path("../web/src/admin/staff.test.tsx").read_text()
    for row in rows:
        src = Path(row["path"]).read_text()
        changed = mutate(row, src)
        assert changed != src, row["id"]
        if row["id"].startswith("W"):
            assert f'it("{row["test"]}"' in web
        else:
            assert row["test"].split("::")[1] in functions(Path("tests/test_staff.py"))
            compile(changed, row["path"], "exec")
