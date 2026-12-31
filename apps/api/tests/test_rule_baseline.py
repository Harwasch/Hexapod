"""A broken ordinary test can never count as a successful rule check."""

from types import SimpleNamespace

import pytest

from tests import check_account_rules as checks


@pytest.mark.parametrize("case", ["failed", "skipped", "absent", "passed"])
def test_clean_run(case: str) -> None:
    guard = checks.Baseline()
    if case != "absent":
        guard.pytest_runtest_logreport(
            SimpleNamespace(when="call", passed=case == "passed", nodeid="chosen")
        )
    assert guard.complete({"chosen"}) == (case == "passed")
