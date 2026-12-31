"""Run from apps/api with a disposable TEST_DATABASE_URL per worker. See ACCOUNTS_RULES."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any


def rules(billing: bool = False, *, rights: bool = False) -> list[dict[str, Any]]:
    inventory = Path("tests/billing_rules.jsonl" if billing else "tests/account_rules.jsonl")
    if rights:
        inventory = Path("tests/data_rights_rules.jsonl")
    return [json.loads(line) for line in inventory.read_text().splitlines()]


def mutate(rule: dict[str, Any], source: str) -> str:
    old, n = str(rule["old"]), int(rule["nth"])
    parts = source.split(old)
    if len(parts) <= n:
        raise ValueError(rule["id"])
    return old.join(parts[:n]) + str(rule["new"]) + old.join(parts[n:])


class Baseline:
    def __init__(self) -> None:
        self.passed: set[str] = set()

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.when == "call" and report.passed:
            self.passed.add(report.nodeid)

    def complete(self, nodes: set[str]) -> bool:
        return self.passed == nodes


def check_clean(nodes: set[str], copy: Path, log: Path) -> None:
    """A missing, skipped or already failing case invalidates the batch."""
    import pytest

    pid = os.fork()
    if not pid:
        with log.open("w") as out:
            os.dup2(out.fileno(), 1)
            os.dup2(out.fileno(), 2)
            import app

            assert app.__file__ and Path(app.__file__).parent == copy / "app"
            baseline = Baseline()
            result = pytest.main(
                ["-q", "--tb=short", "-p", "no:cacheprovider", *sorted(nodes)],
                plugins=[baseline],
            )
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0 if result == 0 and baseline.complete(nodes) else 1)
    if os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]):
        raise SystemExit(f"Clean run failed. See {log.name}")
    sys.stdout.write(f"Baseline passed {len(nodes)} tests\n")
    sys.stdout.flush()


class First:
    """Collect the account files and require a call failure in the named case."""

    def __init__(self, node: str) -> None:
        self.node = node
        self.failed = ""

    def pytest_collection_modifyitems(self, items: list[Any]) -> None:
        items.sort(key=lambda item: item.nodeid != self.node)
        if items[0].nodeid != self.node:
            raise ValueError(self.node)

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.failed and report.when == "call":
            self.failed = report.nodeid

    def pytest_runtest_teardown(self, item: Any) -> None:
        # No other failure can substitute for a failure of this exact case.
        if item.nodeid == self.node and not self.failed:
            item.session.shouldstop = "Named test did not detect the change"


def run() -> None:
    # Load native dependencies once, before forking an isolated interpreter per case.
    import importlib

    billing = "--billing" in sys.argv
    if billing:
        sys.argv.remove("--billing")
    rights = sys.argv[1:2] == ["--rights"]
    if rights:
        del sys.argv[1]
    listing = rules(billing, rights=rights)
    if sys.argv[1:] == ["--list"]:
        for rule in listing:
            test = rule["test"].replace("::", ".py::")
            sys.stdout.write(f"{rule['id']} {rule['rule']} → tests/test_{test}\n")
        return

    import pytest

    for package in (
        "sqlalchemy",
        "alembic",
        "boto3",
        "moto",
        "fastapi",
        "geoalchemy2",
        "numpy",
        "scipy",
        "cv2",
        "pydantic",
        "jwt",
        "psycopg",
    ):
        importlib.import_module(package)

    root = Path(os.environ["PIECE"])
    if not os.environ.get("TEST_DATABASE_URL"):
        raise SystemExit("Set TEST_DATABASE_URL to a disposable database")
    os.environ["API_WARM_START"] = "false"
    os.environ["PIPELINE_DIR"] = str(Path("../../tools/pipeline").resolve())
    sys.dont_write_bytecode = True
    failed = False
    unknown = set(sys.argv[1:]) - {r["id"] for r in listing}
    if unknown:
        raise ValueError(unknown)
    files = sorted({"tests/test_" + r["test"].split("::")[0] + ".py" for r in listing})
    with tempfile.TemporaryDirectory(dir=root) as folder:
        copy = Path(folder)
        shutil.copytree("app", copy / "app", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree("alembic", copy / "alembic", ignore=shutil.ignore_patterns("__pycache__"))
        sys.path[:0] = [folder, str(Path.cwd())]
        selected = [r for r in listing if len(sys.argv) == 1 or r["id"] in sys.argv[1:]]
        nodes = {"tests/test_" + r["test"].replace("::", ".py::") for r in selected}
        check_clean(nodes, copy, root / f"clean-{selected[0]['id']}.log")
        for rule in selected:
            key = rule["id"]
            path = Path(rule["path"])
            src = path.read_text()
            target = copy / path
            target.write_text(mutate(rule, src))
            node = "tests/test_" + rule["test"].replace("::", ".py::")
            log = root / f"rule-{key}.log"
            pid = os.fork()
            if not pid:
                with log.open("w") as out:
                    os.dup2(out.fileno(), 1)
                    os.dup2(out.fileno(), 2)
                    import app

                    assert app.__file__ and Path(app.__file__).parent == copy / "app"
                    first = First(node)
                    if billing:
                        files = [node]
                    result = pytest.main(
                        ["-xq", "--tb=short", "-p", "no:cacheprovider", *files], plugins=[first]
                    )
                    sys.stdout.flush()
                    sys.stderr.flush()
                    module = sys.modules.get(".".join(path.with_suffix("").parts))
                    loaded = module and module.__file__ == str(target)
                    if path.parts[0] == "alembic":
                        # Upgrade tests load the copy relative to the application package.
                        loaded = (
                            node
                            in {
                                "tests/test_account_contract.py::test_tenant_upgrade",
                                "tests/test_organization_migration.py::test_release_ddl",
                                "tests/test_billing_rules.py::test_billing_schema",
                                "tests/test_staff.py::test_staff_upgrade",
                                "tests/test_rights_recovery.py::test_redaction_upgrade",
                            }
                            and target.is_file()
                        )
                    os._exit(0 if loaded and result == 1 and first.failed == node else 1)
            status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
            target.write_text(src)
            failed |= status != 0
            verdict = "caught" if status == 0 else "CHECK"
            sys.stdout.write(f"{key} {verdict} {node}\n")
            sys.stdout.flush()

    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    run()
