"""Exercise application tests with real policies. Use only on a disposable cluster.

PYTEST_ADDOPTS=--tenant-rls works for both pytest and the four-database runner.
Role lifecycle tests exercise both switch positions and manage their own policies.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

import pytest
from sqlalchemy import Engine

LIFECYCLE = {
    "test_join_rls",
    "test_ops_rls",
    "test_ops_walk",
    "test_ops_totals",
    "test_ops_flows",
    "test_ops_pinned",
    "test_ops_writes",
    "test_ops_recovery",
}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--tenant-rls", action="store_true", help="Install tenant policies for application tests"
    )


@contextmanager
def lock(name: str, *, shared: bool = False) -> Iterator[TextIO]:
    import fcntl

    # apitest workers share their checkout but have separate databases and TMPDIRs.
    directory = Path(".pytest_cache")
    directory.mkdir(exist_ok=True)
    with (directory / name).open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield handle


def alone(lease: TextIO) -> bool:
    import fcntl

    # Caller holds the coordinator lock. Upgrade only if we are the sole user.
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fcntl.flock(lease, fcntl.LOCK_SH)
        return False
    fcntl.flock(lease, fcntl.LOCK_SH)
    return True


@contextmanager
def policies(engine: Engine) -> Iterator[None]:
    from app.scripts.tenant_security import install, uninstall

    # CREATE ROLE is cluster-wide. The first user creates it and the last retires it.
    with Path(".pytest_cache/ops-membership").open("a+") as lease:
        with lock("ops-coordinator"), engine.begin() as c:
            if alone(lease):
                c.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
            install(c)
        try:
            yield
        finally:
            with lock("ops-coordinator"):
                with engine.begin() as c:
                    uninstall(c)
                    if alone(lease):
                        c.exec_driver_sql("DROP ROLE teloverse_tenant")
                lease.close()


@pytest.fixture(scope="module", autouse=True)
def tenant_suite(request: pytest.FixtureRequest) -> Iterator[None]:
    if request.path.stem in LIFECYCLE:
        with lock("ops-lifecycle"):
            yield
    elif request.config.getoption("--tenant-rls"):
        with (
            lock("ops-lifecycle", shared=True),
            policies(request.getfixturevalue("engine")),
            pytest.MonkeyPatch.context() as patch,
        ):
            patch.setenv("TENANT_RLS", "true")
            # app.main and its cached settings already exist before fixture setup.
            from app.config import get_settings
            from app.main import app

            patch.setattr(get_settings(), "tenant_rls", True)
            patch.setattr(app.state.settings, "tenant_rls", True)
            yield
    else:
        yield


def read_scope_cost(statements: list[str]) -> int:
    """One transaction-local scope SELECT is the entire RLS allowance for a read."""
    import os

    scopes = sum(sql.startswith("SELECT public.teloverse_scope(") for sql in statements)
    assert scopes <= int(os.getenv("TENANT_RLS") == "true")
    return scopes
