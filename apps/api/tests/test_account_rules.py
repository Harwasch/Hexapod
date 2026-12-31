"""Fail on a stale rule, target test, or source snippet before running mutations."""

import ast
from functools import cache
from pathlib import Path

from tests.check_account_rules import mutate, rules


@cache
def functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    cases = set()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        cases.add(node.name)
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr == "parametrize"
                and isinstance(decorator.args[1], (ast.List, ast.Tuple))
            ):
                for value in decorator.args[1].elts:
                    if isinstance(value, ast.Constant) and isinstance(value.value, (str, bool)):
                        cases.add(f"{node.name}[{value.value}]")
    return cases


def test_rule_inventory() -> None:
    inventory = rules()
    ids = {r["id"] for r in inventory}
    assert len(ids) == len(inventory)
    assert {f"C{i}" for i in range(104)} <= ids
    assert {f"A{i}" for i in range(152)} | {f"B{i}" for i in range(126)} <= ids
    for rule in inventory:
        module, name = rule["test"].split("::")
        assert name in functions(Path(f"tests/test_{module}.py")), rule["id"]
        src = Path(rule["path"]).read_text()
        changed = mutate(rule, src)
        assert src != changed, rule["id"]
        compile(changed, rule["path"], "exec")
