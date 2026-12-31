"""Run from apps/api with PIECE and a disposable TEST_DATABASE_URL, optionally naming IDs."""

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from check_account_rules import First, check_clean, mutate  # type: ignore[import-not-found]


def check(rule: dict[str, Any], root: Path, log: Path) -> bool:
    target = root / rule["path"]
    original = target.read_text()
    changed = mutate(rule, original)
    if target.suffix == ".py":
        compile(changed, str(target), "exec")
    target.write_text(changed)
    test = rule["test"]
    try:
        with log.open("w") as output:
            if test.startswith(("pages", "config")):
                args = (
                    [
                        "node",
                        "--test",
                        "--test-name-pattern",
                        test.split("::")[1],
                        "infra/ops/pages.test.mjs",
                    ]
                    if test.startswith("pages")
                    else [
                        "python3",
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        ".github/scripts",
                        "-p",
                        "test_ops_config.py",
                        "-k",
                        test.split("::")[1],
                    ]
                )
                code = subprocess.run(
                    args, cwd=root, stdout=output, stderr=subprocess.STDOUT
                ).returncode
                result = log.read_text()
                return code == 1 and (
                    "not ok 1" in result or "FAIL: " + test.split("::")[1] in result
                )
            node = "tests/test_" + test.replace("::", ".py::")
            pid = os.fork()
            if not pid:
                os.dup2(output.fileno(), 1)
                os.dup2(output.fileno(), 2)
                os.chdir(root / "apps/api")
                sys.path.insert(0, os.getcwd())
                import pytest

                first = First(node)
                code = pytest.main(
                    ["-q", "--tb=short", "-p", "no:cacheprovider", node], plugins=[first]
                )
                sys.stdout.flush()
                sys.stderr.flush()
                loaded = (
                    target.suffix == ".json"
                    or "alembic" in target.parts
                    or any(
                        getattr(m, "__file__", None) == str(target)
                        for m in list(sys.modules.values())
                    )
                )
                os._exit(0 if loaded and code == 1 and first.failed == node else 1)
            return os.waitpid(pid, 0)[1] == 0
    finally:
        target.write_text(original)


def main() -> None:
    piece = Path(os.environ["PIECE"])
    assert os.environ["TEST_DATABASE_URL"]
    inventory = [
        json.loads(line) for line in Path("tests/ops_rules.jsonl").read_text().splitlines()
    ]
    selected = set(sys.argv[1:]) or {r["id"] for r in inventory}
    assert selected and selected <= {r["id"] for r in inventory}
    sys.dont_write_bytecode = True
    os.environ["API_WARM_START"] = "false"
    os.environ["PIPELINE_DIR"] = str(Path("../../tools/pipeline").resolve())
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
    failed = False
    with tempfile.TemporaryDirectory(dir=piece) as folder:
        root = Path(folder)
        repo = Path.cwd().parents[1]
        for path in (
            "apps/api/app",
            "apps/api/alembic",
            "apps/api/tests",
            "infra/ops",
            "scripts/test_loopback",
            ".github/scripts",
        ):
            shutil.copytree(
                repo / path, root / path, ignore=shutil.ignore_patterns("__pycache__", ".env*")
            )
        for path in (
            "apps/api/alembic.ini",
            "tools/pipeline/tests/fullres_scene.py",
            "apps/api/pyproject.toml",
            ".github/dependabot.yml",
            ".github/workflows/ci.yml",
        ):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / path, root / path)
        cases = [rule for rule in inventory if rule["id"] in selected]
        if any(r["test"] == "pages::source" for r in cases):
            for site in ("web", "home"):
                src = repo / "apps" / site
                dest = root / "apps" / site
                for folder in ("src", "public"):
                    shutil.copytree(
                        src / folder, dest / folder, ignore=shutil.ignore_patterns(".env*")
                    )
                for html in src.glob("*.html"):
                    shutil.copyfile(html, dest / html.name)
        nodes = {
            "tests/test_" + r["test"].replace("::", ".py::")
            for r in cases
            if r["test"].startswith(("ops_", "join_rls::"))
        }
        if nodes:
            api = root / "apps/api"
            locks = piece / "ops-locks"
            locks.mkdir(exist_ok=True)
            (api / ".pytest_cache").symlink_to(locks, target_is_directory=True)
            os.chdir(api)
            sys.path.insert(0, str(api))
            check_clean(nodes, api, piece / ("baseline-" + cases[0]["id"] + ".log"))
            # For the catalogue walks, share only imports that precede the installer.
            if all(r["path"] == "apps/api/app/scripts/tenant_security.py" for r in cases):
                importlib.import_module("tests.conftest")
                assert "app.scripts.tenant_security" not in sys.modules
        for rule in inventory:
            key = rule["id"]
            if key in selected:
                ok = check(rule, root, piece / f"rule-{key}.log")
                failed |= not ok
                sys.stdout.write(f"{key} {'caught' if ok else 'CHECK'} {rule['test']}\n")
                sys.stdout.flush()
    sys.exit(int(failed))


if __name__ == "__main__":
    main()
