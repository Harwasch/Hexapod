"""Check that the billing inventory stays executable after schema and code changes."""

import ast
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, text

import app
from tests.check_account_rules import mutate, rules
from tests.test_place_migration import load


def test_billing_schema(engine: Engine) -> None:
    migration = load(
        str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0080_billing.py")
    )
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        insert = text(
            "INSERT INTO accounts(id, name, created_at, plan) "
            "VALUES (gen_random_uuid(), 'Home', now(), 'old') RETURNING id"
        )
        key = db.scalar(insert)
        migration.upgrade()
        assert db.execute(
            text("SELECT plan, billing_state FROM accounts WHERE id=:id"), {"id": key}
        ).one() == ("old", {})
        assert (
            db.scalar(
                text(
                    "SELECT is_nullable FROM information_schema.columns "
                    "WHERE table_name='deletion_receipts' AND column_name='pending_storage'"
                )
            )
            == "YES"
        )
        indexes = dict(
            db.execute(
                text("SELECT indexname,indexdef FROM pg_indexes WHERE indexname LIKE 'billing_%'")
            )
            .tuples()
            .all()
        )
        for mode in ("live", "test"):
            ddl = indexes["billing_customer_" + mode]
            assert "UNIQUE" in ddl and "'" + mode + "'" in ddl and "'customer'" in ddl
        assert (
            "UNIQUE" in indexes["billing_receipt"]
            and "billing.webhook" in indexes["billing_receipt"]
        )


def test_inventory() -> None:
    inventory = rules(billing=True)
    assert len({r["id"] for r in inventory}) == len(inventory) > 187
    for rule in inventory:
        module, name = rule["test"].split("::")
        tree = ast.parse(Path(f"tests/test_{module}.py").read_text())
        assert any(
            isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name == name.split("[")[0]
            for f in tree.body
        ), rule["id"]
        src = Path(rule["path"]).read_text()
        changed = mutate(rule, src)
        assert changed != src, rule["id"]
        compile(changed, rule["path"], "exec")
