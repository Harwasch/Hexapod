from pathlib import Path

from tests.check_account_rules import mutate
from tests.check_join_web import rules


def test_joined_screen_rules() -> None:
    inventory = rules()
    assert len(inventory) == len({r["id"] for r in inventory}) >= 34
    guide = Path("../../docs/ACCOUNTS_RULES.md").read_text()
    for rule in inventory:
        original = Path(rule["path"]).read_text()
        assert mutate(rule, original) != original
        assert rule["test"] in (Path("../web") / rule["file"]).read_text()
        assert rule["id"] in guide and rule["rule"] in guide
