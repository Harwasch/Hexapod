"""A changed rule, file, test or mutation must be reconciled before release."""

import ast
import json
from pathlib import Path

from tests.check_account_rules import mutate


def test_ops_inventory() -> None:
    root = Path("../..")
    rules = [json.loads(line) for line in Path("tests/ops_rules.jsonl").read_text().splitlines()]
    assert [r["id"] for r in rules] == [f"O{i}" for i in range(len(rules))]
    for rule in rules:
        path = root / rule["path"]
        source = path.read_text()
        changed = mutate(rule, source)
        assert changed != source
        if path.suffix == ".py":
            ast.parse(changed)
        module, name = rule["test"].split("::")
        if module == "config":
            tests = root / ".github/scripts/test_ops_config.py"
        elif module == "pages":
            tests = root / "infra/ops/pages.test.mjs"
        else:
            tests = Path(f"tests/test_{module}.py")
        assert name.split("[")[0] in tests.read_text(), rule["id"]
