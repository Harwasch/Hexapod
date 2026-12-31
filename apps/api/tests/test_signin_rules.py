"""Detect stale sign-in checks without running any modified source."""

import re
from pathlib import Path

from tests.check_account_rules import mutate
from tests.check_signin_rules import rules


def test_signin_rule_inventory() -> None:
    inventory = rules()
    assert len({r["id"] for r in inventory}) == len(inventory)
    assert {r["id"][0] for r in inventory} == set("PJWDF")
    for rule in inventory:
        assert rule["test"] and rule["test"] != "pending"
        if rule["id"].startswith("D"):
            assert rule["test"] == "database_authority"
            continue
        path = Path(rule["path"])
        src = path.read_text()
        changed = mutate(rule, src)
        assert changed != src, rule["id"]
        if rule["id"].startswith("P"):
            compile(changed, rule["path"], "exec")
            module, test = rule["test"].split("::")
            assert "def " + test + "(" in Path(f"tests/test_{module}.py").read_text()


def test_signin_rules_in_guide() -> None:
    indexed = set()
    for line in Path("../../docs/SIGN_IN_RULES.md").read_text().splitlines():
        if not line.startswith("|"):
            continue
        checks = line.split("|")[2].strip()
        for key, first, end in re.findall(r"([PJWDF])(\d+)(?:\u2013[PJWDF](\d+))?", checks):
            for n in range(int(first), int(end or first) + 1):
                indexed.add(f"{key}{n}")
    assert indexed == {r["id"] for r in rules()}


def test_local_runtime_is_in_mutation_copy(tmp_path: Path) -> None:
    from tests.check_signin_rules import copy_client

    root = copy_client(tmp_path, False)
    for name in ("test/local.test.mjs", "test/local.mjs"):
        assert (root / name).read_bytes() == (Path("../auth") / name).read_bytes()
    assert (tmp_path / "scripts/test_loopback/network.mjs").is_file()
