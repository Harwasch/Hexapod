"""Use the accounts removal method against the two mock transports on a copy."""

import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CLAIM = "test_provider_choice.py::test_openai_choice[False]"
LIVE = "api.check_providers and isinstance(model, Astra) and not await api.beat()"
RULES = [
    ("P1", "api", '"X-Provider-Checks": "1"', '"X-Provider-Checks": "0"', CLAIM, 1),
    ("P2", "api", 'response.headers.get("X-Provider-Checks") == "1"', "False", CLAIM, 1),
    (
        "P3",
        "api",
        'response.headers.get("X-OpenAI-Allowed") == "1"',
        "True",
        "test_provider_choice.py::test_openai_choice[None]",
        1,
    ),
    ("P4", "calls", LIVE, "False", CLAIM, 1),
    ("P5", "calls", LIVE, "False", "test_provider_choice.py::test_withdraw_at_preflight[True]", 1),
    (
        "P6",
        "calls",
        "and not allowed:",
        "and False:",
        "test_provider_choice.py::test_withdraw_at_preflight[False]",
        1,
    ),
    ("P7", "calls", LIVE, "False", "test_provider_choice.py::test_withdraw_after_reservation", 2),
    (
        "P8",
        "api",
        'response.headers.get("X-Provider-Checks") == "1"',
        "True",
        "test_loop.py::test_count_reserve_stream_settle_then_responses",
        1,
    ),
]


def check(folder: Path, *nodes: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "--tb=no", "-p", "no:cacheprovider", "-q", *nodes],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> None:
    repo = Path(__file__).resolve().parents[3]
    mutate = runpy.run_path(str(repo / "apps/api/tests/check_account_rules.py"))["mutate"]
    with tempfile.TemporaryDirectory(dir=os.environ["PIECE"]) as directory:
        copy = Path(directory) / "tools/agent-cloud"
        for name in ("runner", "tests"):
            shutil.copytree(
                repo / "tools/agent-cloud" / name,
                copy / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        shutil.copytree(repo / "scripts/test_loopback", Path(directory) / "scripts/test_loopback")
        cases = sorted({"tests/" + r[4] for r in RULES})
        baseline = check(copy, *cases)
        if baseline.returncode or f"{len(cases)} passed" not in baseline.stdout:
            raise SystemExit("Provider baseline failed")
        failures = 0
        for key, module, old, new, test, nth in RULES:
            path = copy / f"runner/{module}.py"
            src = path.read_text()
            changed = mutate(dict(old=old, new=new, nth=nth, id=key), src)
            compile(changed, str(path), "exec")
            path.write_text(changed)
            node = "tests/" + test
            result = check(copy, node)
            caught = result.returncode == 1 and "FAILED " + node in result.stdout
            print(key, "caught" if caught else "CHECK", node, flush=True)
            failures += not caught
            path.write_text(src)
        if failures:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
