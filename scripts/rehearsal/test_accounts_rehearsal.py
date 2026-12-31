"""Disposable copy drill. Run with the API venv and an isolated local PGPORT."""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
PIN = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
SCRIPT = ROOT / "scripts/accounts-rehearsal"
PASSWORD = "Example-canary!%29"
MARKS = [
    "Example Visitor",
    "visitor@example.com",
    "live.example.com",
    PASSWORD,
    quote(PASSWORD, safe=""),
    "127.0.0.1",
    "private-failure",
    "Traceback",
    "postgresql",
    "psycopg",
]


def run(env, *args, passed=False):
    proc = subprocess.run(
        [sys.executable, "-IB", str(SCRIPT), *map(str, args)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
        check=False,
    )
    assert all(mark not in proc.stdout for mark in MARKS), "unsafe rehearsal output"

    lines = proc.stdout.splitlines()
    assert lines and lines[-1].startswith("{"), "missing rehearsal summary"
    result = json.loads(lines[-1])
    failed = [k for k, step in result["steps"].items() if not step["ok"]]
    assert (proc.returncode == 0) == passed, failed
    assert result["passed"] is passed
    if passed:
        print("Verified", len(result["tables"]), "tables", result["facts"])
    return result


@pytest.fixture
def direct(tmp_path):
    user = quote(os.environ["PGADMIN"], safe="")
    address = f"postgresql://{user}:{quote(PASSWORD, safe='')}@127.0.0.1:{os.environ['PGPORT']}/practice"
    return {
        "COPY_DATABASE_URL": address,
        "COPY_HOST": "127.0.0.1",
        "LIVE_HOST": "live.example.com",
        "TMPDIR": str(tmp_path),
        "APP_ENV": "production",
        "BACKUP_TO_STORAGE": "true",
        "RETENTION_PURGE_EVERY_S": "1",
        "API_WARM_START": "true",
        "WORLD_LIFECYCLE_ENABLED": "true",
        "DATA_EXPORT": "true",
        "BILLING": "live",
        "CUSTOMER_AUTH_BASE_URL": "https://live.example.com",
        "PGHOSTADDR": "192.0.2.1",
        "PGOPTIONS": "private-failure",
        "PGSSLMODE": "require",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"COPY_DATABASE_URL": ""},
        {"COPY_HOST": ""},
        {"LIVE_HOST": ""},
        {"COPY_HOST": "localhost"},
        {"LIVE_HOST": "127.0.0.1"},
        {
            "COPY_HOST": "db.example.com",
            "COPY_DATABASE_URL": "postgresql://user@db.example.com/db",
        },
        {
            "COPY_HOST": "db.example.com",
            "LIVE_HOST": "DB.EXAMPLE.COM",
            "COPY_DATABASE_URL": "postgresql://user@db.example.com/db?sslmode=require",
        },
        {
            "COPY_HOST": "db-pooler.example.com",
            "COPY_DATABASE_URL": "postgresql://user@db-pooler.example.com/db?sslmode=require",
        },
        {
            "COPY_HOST": "db.example.com",
            "COPY_DATABASE_URL": "postgresql://user@db.example.com:6432/db?sslmode=require",
        },
        {"COPY_DATABASE_URL": "postgresql://user@127.0.0.1/db?host=live.example.com"},
        {"COPY_DATABASE_URL": "postgresql://user@127.0.0.1/db?hostaddr=192.0.2.1"},
        {"COPY_DATABASE_URL": "postgresql://user@127.0.0.1/db?service=private-failure"},
        {
            "COPY_DATABASE_URL": "postgresql://user@127.0.0.1/db?sslmode=require&sslmode=disable"
        },
        {"COPY_DATABASE_URL": "postgresql://user@127.0.0.1,live.example.com/db"},
        {"COPY_DATABASE_URL": "private-failure"},
        {"COPY_DATABASE_FILE": "/missing"},
    ],
    ids=lambda d: next(iter(d)),
)
def test_refusal(tmp_path, direct, change):
    result = run(direct | change, ROOT, ROOT, PIN, tmp_path / "receipt")
    assert result["checks"]["address"] is False
    assert "connect" not in result["steps"]


def test_file_and_source(tmp_path, direct):
    f = tmp_path / "address"
    f.write_text(direct.pop("COPY_DATABASE_URL"))
    direct["COPY_DATABASE_FILE"] = str(f)
    f.chmod(0o644)
    assert not run(direct, ROOT, ROOT, PIN, tmp_path / "state")["checks"]["address"]
    f.chmod(0o600)
    assert not run(direct, ROOT, ROOT, PIN, tmp_path / "state")["checks"]["sources"]
    assert not run(direct, ROOT, ROOT, PIN, tmp_path / "state", "private-failure")[
        "passed"
    ]
    alias = tmp_path / "alias"
    alias.symlink_to(f)
    direct["COPY_DATABASE_FILE"] = str(alias)
    assert not run(direct, ROOT, ROOT, PIN, tmp_path / "state")["checks"]["address"]


def git_source(path, ref):
    # A detached disposable source copy reading only already available Git objects.
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    objects = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-path", "objects"],
        cwd=ROOT,
        text=True,
    )
    (path / ".git/objects/info/alternates").write_text(objects)
    (path / ".git/HEAD").write_text(
        subprocess.check_output(["git", "rev-parse", ref], cwd=ROOT, text=True)
    )

    subprocess.run(
        [
            "git",
            "restore",
            "--source=HEAD",
            "--staged",
            "--worktree",
            "--",
            "apps/api/app",
            "apps/api/alembic",
            "apps/api/alembic.ini",
            "tools/pipeline",
            "tools/captures",
            *(
                ["scripts/test_loopback", "scripts/accounts-rehearsal"]
                if ref == PIN
                else []
            ),
        ],
        cwd=path,
        check=True,
    )


def test_release_sources(tmp_path, direct, copy_db):
    joined = tmp_path / "joined"
    old = tmp_path / "previous"
    git_source(joined, PIN)
    git_source(old, "352d14516")
    state = tmp_path / "receipt"
    args = (joined, old, PIN, state)
    assert not run(direct, *args)["checks"]["revision"]
    assert not run(direct, joined, old, state)["passed"]
    for pin in (
        PIN[:10],
        "0" * 40,
        "HEAD",
        old.joinpath(".git/HEAD").read_text().strip(),
    ):
        assert not run(direct, joined, old, pin, state)["checks"]["sources"]
    back = old.joinpath(".git/HEAD").read_text().strip()
    assert not run(direct, old, old, back, state)["checks"]["sources"]
    assert not run(direct, joined, joined, PIN, state)["checks"]["sources"]
    extra = joined / "apps/api/app/extra.py"
    extra.touch()
    assert not run(direct, *args)["checks"]["sources"]
    extra.unlink()
    tracked = joined / "apps/api/alembic.ini"
    tracked.write_text("")
    assert not run(direct, *args)["checks"]["sources"]
    subprocess.run(["git", "add", str(tracked)], cwd=joined, check=True)
    assert not run(direct, *args)["checks"]["sources"]


@pytest.fixture
def copy_db(tmp_path, direct):
    name = "practice_" + uuid.uuid4().hex
    url = direct["COPY_DATABASE_URL"].removesuffix("practice")
    direct["COPY_DATABASE_URL"] = url + name
    with psycopg.connect(url + "postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(url + name, autocommit=True) as db:
                yield db
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.mark.parametrize("interrupted", [False, True])
def test_copy(tmp_path, direct, copy_db, interrupted):
    db = copy_db
    old = tmp_path / "previous"
    git_source(old, "352d14516")
    state = tmp_path / "receipt"
    joined = tmp_path / "joined"
    git_source(joined, PIN)
    args = (joined, old, PIN, state)
    assert not run(direct, *args)["checks"]["revision"]
    env = {
        "PYTHONPATH": str(ROOT / "scripts/test_loopback"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "ALEMBIC_DATABASE_URL": direct["COPY_DATABASE_URL"].replace(
            "postgresql:", "postgresql+psycopg:"
        ),
    }
    # Use archived files so there is no checkout-specific application configuration.
    base = tmp_path / "base"
    base.mkdir()
    archive = subprocess.check_output(
        [
            "git",
            "archive",
            "352d14516",
            "apps/api/app",
            "apps/api/alembic",
            "apps/api/alembic.ini",
        ],
        cwd=ROOT,
    )
    subprocess.run(["tar", "-x", "-C", str(base)], input=archive, check=True)
    assert (
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "0091_photo_poses"],
            cwd=base / "apps/api",
            env=env,
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    db.execute("""INSERT INTO accounts(id,principal_id,email,created_at)
                  VALUES(gen_random_uuid(),'example-a','visitor@example.com',now()),
                        (gen_random_uuid(),'example-b','Visitor@example.com',now())""")
    db.execute("""INSERT INTO scenes(id,name,owner_id,phone_owned,keep_improving,version,created_at)
                  SELECT gen_random_uuid(),'Example Visitor',id,false,false,0,now()
                  FROM accounts WHERE principal_id IS NOT NULL""")
    if not interrupted:
        f = tmp_path / "private"
        f.touch(mode=0o600)
        f.write_text(direct.pop("COPY_DATABASE_URL") + "\n")
        direct["COPY_DATABASE_FILE"] = str(f)
        assert not run(direct, old, old, PIN, state)["checks"]["sources"]
        result = run(direct, *args, passed=True)
        assert all(step["ok"] for step in result["steps"].values())
        assert result["tables"]["public.scenes"]["owned"] == 2
        assert result["facts"]["signins"] == 2
        assert result["facts"]["scheduled_jobs"] == 0
        assert db.execute("SELECT count(*) FROM scenes").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM accounts").fetchone() == (4,)
        return
    # An interrupted drill resumes only from its original private baseline.
    crash = """import runpy,sys,os
m=runpy.run_path(sys.argv[1])
m['main'].__globals__['verify']=lambda *a,**k:os._exit(77)
m['main'](sys.argv[2:])"""
    status = subprocess.run(
        [sys.executable, "-IB", "-c", crash, str(SCRIPT), *map(str, args)],
        env=direct,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert all(mark.encode() not in status.stdout + status.stderr for mark in MARKS)
    assert status.returncode == 77, "interruption point not reached"
    assert state.stat().st_mode & 0o777 == 0o600
    assert not any(mark in state.read_text() for mark in MARKS)
    assert not run(direct, joined, old, PIN, tmp_path / "fresh")["checks"]["revision"]
    assert not run(direct, joined, old, PIN, tmp_path / "absent", "--resume")["passed"]
    assert not run(direct, *args)["passed"]
    original = state.read_bytes()
    damaged = json.loads(original)
    damaged["facts"]["duplicate_emails"] = "private-failure"
    state.write_text(json.dumps(damaged))
    assert not run(direct, *args, "--resume")["checks"]["revision"]
    state.write_bytes(original)
    state.chmod(0o640)
    assert not run(direct, *args, "--resume")["checks"]["revision"]
    state.chmod(0o600)
    report = run(direct, *args, "--resume", passed=True)
    assert report["checks"]["owners"] and report["checks"]["identities"]
    assert report["facts"]["duplicate_emails"] == 1
    assert report["facts"]["cleanup"] == 0
    assert report["facts"]["reads"] > 0 and report["facts"]["writes"] > 0
    assert report["facts"]["scheduled_jobs"] == 0
    assert db.execute("SELECT count(*) FROM scenes").fetchone() == (2,)
    assert db.execute("SELECT count(*) FROM retention_passes").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)

    def fault(check):
        assert run(direct, *args, "--resume")["checks"][check] is False

    with pytest.raises(psycopg.errors.UniqueViolation):
        db.execute(
            "CREATE UNIQUE INDEX CONCURRENTLY practice_bad ON accounts(lower(email))"
        )
    fault("indexes")
    db.execute("DROP INDEX practice_bad")
    db.execute(
        "ALTER TABLE accounts ADD CONSTRAINT practice_pending CHECK (created_at IS NOT NULL) NOT VALID"
    )
    fault("constraints")
    db.execute("ALTER TABLE accounts DROP CONSTRAINT practice_pending")
    db.execute("CREATE TEMP TABLE original AS SELECT * FROM scenes")
    db.execute(
        "UPDATE scenes SET owner_id=(SELECT id FROM accounts WHERE principal_id='example-b')"
    )
    fault("owners")
    db.execute(
        "UPDATE scenes SET owner_id=o.owner_id FROM original o WHERE scenes.id=o.id"
    )
    db.execute("UPDATE scenes SET id=gen_random_uuid()")
    fault("rows")
    db.execute("DELETE FROM scenes")
    fault("counts")
    db.execute("INSERT INTO scenes SELECT * FROM original")
    db.execute("DELETE FROM memberships")
    fault("identities")
    db.execute(
        "INSERT INTO memberships(account_id,person_id,role,joined_at) SELECT legacy_account_id,id,'owner',now() FROM people"
    )
    db.execute("DELETE FROM people WHERE principal_id='example-a'")
    fault("identities")


@pytest.mark.parametrize(
    "change",
    [
        {"host": "live.example.com"},
        {"hostaddr": "192.0.2.2"},
        {"port": 6432},
        {"server_version": 170007},
        {"server_version": 190000},
        {"ssl_in_use": False},
    ],
)
def test_connected_server(change):
    import runpy
    from types import SimpleNamespace

    from sqlalchemy.engine import make_url

    check = runpy.run_path(str(SCRIPT))["check_server"]
    target = make_url("postgresql://copy.example.com:5432/db?hostaddr=192.0.2.1")
    info = {
        "host": "copy.example.com",
        "hostaddr": "192.0.2.1",
        "port": 5432,
        "server_version": 180001,
        "ssl_in_use": True,
    }

    def connection(values):
        return SimpleNamespace(
            info=SimpleNamespace(**values), pgconn=SimpleNamespace(**values)
        )

    check(connection(info), target, {}, {})
    with pytest.raises(ValueError):
        check(connection(info | change), target, {}, {})


def test_wake_and_pin(monkeypatch, direct):
    import runpy
    from types import SimpleNamespace

    module = runpy.run_path(str(SCRIPT))
    for key in ("COPY_DATABASE_URL", "COPY_HOST", "LIVE_HOST"):
        monkeypatch.setenv(key, direct[key])
    monkeypatch.delenv("COPY_DATABASE_FILE", raising=False)
    target = module["address"]()
    attempts = []
    clock = [0]

    def wake(url):
        attempts.append(url)
        if len(attempts) < 3:
            raise psycopg.OperationalError("private-failure")
        return "ready"

    def delay(seconds):
        clock[0] += seconds

    scope = module["connect"].__globals__
    monkeypatch.setitem(scope, "open_db", wake)
    monkeypatch.setitem(
        scope, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=delay)
    )
    db, connected = module["connect"](target)
    assert db == "ready" and len(attempts) == 3
    assert connected.query["hostaddr"] == "127.0.0.1"

    def down(url):
        raise psycopg.OperationalError("private-failure")

    monkeypatch.setitem(scope, "open_db", down)
    clock[0] = 0
    with pytest.raises(ValueError):
        module["connect"](target)
    assert 50 <= clock[0] <= 60


def test_copy_tls(monkeypatch):
    import runpy

    module = runpy.run_path(str(SCRIPT))
    monkeypatch.setenv("COPY_HOST", "copy.example.com")
    monkeypatch.setenv("LIVE_HOST", "live.example.com")
    monkeypatch.delenv("COPY_DATABASE_FILE", raising=False)
    for mode in ["disable", "prefer", "allow", "require", "verify-ca", "verify-full"]:
        monkeypatch.setenv(
            "COPY_DATABASE_URL", "postgresql://user@copy.example.com/db?sslmode=" + mode
        )
        if mode in {"require", "verify-ca", "verify-full"}:
            assert module["address"]().host == "copy.example.com"
        else:
            with pytest.raises(ValueError):
                module["address"]()
