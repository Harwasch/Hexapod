"""No real login, service, model or Claude Code invocation in these tests."""

import asyncio
import base64
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import scene_bytes
from test_sandbox import require_bwrap

from room_bench import bridge, egress, inputs, model, runner, sandbox
from room_bench.inputs import Route, Session, prepare
from room_bench.judging import JudgeEndpoint, monitored_judge
from room_bench.model import binary_chunk, load_glb
from room_bench.simulated import build


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sandbox.Claude:
    home = tmp_path / "user"
    config = home / ".claude"
    config.mkdir(parents=True)
    (config / ".credentials.json").write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "expiresAt": time.time_ns() // 1_000_000 + 4 * 60 * 60_000,
                    "accessToken": "login-fixture",
                }
            }
        )
    )
    (config / "settings.json").write_text("unrelated settings")
    (home / ".claude.json").write_text("unrelated sessions")
    for sub in ("projects/old", "skills", "plugins", "hooks", "memory"):
        directory = config / sub
        directory.mkdir(parents=True)
        (directory / "transcript.jsonl").write_text("unrelated transcript")
    binary = tmp_path / "bin"
    binary.mkdir()
    executable = binary / "claude"
    executable.touch(mode=0o700)
    with monkeypatch.context() as patch:
        patch.setenv("HOME", str(home))
        patch.setenv("PATH", str(binary))
        login = sandbox.Claude.installed()
    assert login == sandbox.Claude(executable, config / ".credentials.json")
    monkeypatch.setattr(sandbox.Claude, "installed", staticmethod(lambda: login))
    return login


def script(fake: sandbox.Claude, body: str, *, persist: bool = True) -> None:
    payload = base64.b64encode(scene_bytes())
    fake.executable.write_text(f"""#!/usr/bin/env python3
import base64,sys,signal,json,os,time,socket,subprocess,traceback
from pathlib import Path
def save_traceback(kind, value, tb):
    with Path("fake-traceback.txt").open("w") as stream:
        traceback.print_exception(kind, value, tb, file=stream)
sys.excepthook=save_traceback
assert sys.argv[1]=="-p"
assert sys.argv[sys.argv.index("--model")+1]=="claude-opus-5-6"
assert sys.argv[sys.argv.index("--effort")+1]=="high"
data=base64.b64decode({payload!r})
print("private-cli-message",flush=True)
print("private-cli-diagnostic",file=sys.stderr,flush=True)
if "TEST_JUDGE" in os.environ and {persist!r}:
    session=Path.home()/".claude/projects/-room/fake.jsonl"
    if "--continue" in sys.argv:
        assert session.read_text()=="private-session"
    else:
        assert not session.exists()
        session.parent.mkdir(parents=True)
        session.write_text("private-session")
{body}
""")


@pytest.fixture
def trace_fake(fake: sandbox.Claude, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read only the fake's diagnostic before the temporary /room disappears."""
    execute = runner.execute

    async def capture(
        job: Session,
        login: sandbox.Claude,
        judge: JudgeEndpoint,
        proxy: Path,
        minutes: float,
        *,
        guided: bool = False,
    ) -> tuple[int, float, runner.Progress]:
        assert login == fake
        code, seconds, progress = await execute(job, login, judge, proxy, minutes, guided=guided)
        if code or any(r["exitCode"] for r in progress.rounds):
            trace = job.work / "fake-traceback.txt"
            if trace.is_file() and not trace.is_symlink():
                print(trace.read_text(), file=sys.stderr)
            else:
                print(f"Fake exited {code} without a Python traceback", file=sys.stderr)
        return code, seconds, progress

    monkeypatch.setattr(runner, "execute", capture)


# Frozen builder arguments and prompts from 46e2d75e0.
BASE_PROMPT = """Rebuild this room as a physically accurate 3D scene.
You have 90 minutes across all rounds. Work in /room. Save a valid room.glb
early, then update it atomically as you improve it. The session stops at the deadline.
Use only the supplied room data in /training. This includes room.json, its listed JPEGs,
axial uint16 mm depth (zero missing), and scan.glb. Poses are camera-to-world
[x,y,z,qx,qy,qz,qw]. Stay in scan coordinates, metres, +Y up. Python, trimesh and Blender
are available. Do not access login files, network services or other sessions.
Match the visible geometry, colours and physical supports. Write a self-contained GLB
with one named mesh node per object and one fixed shell of class shell. Give each node
extras class, movable (boolean), material, massKg, massSource (estimated unless measured)
and collision (static for fixed geometry or an array of convex mesh child node names).
You can use room_bench.model.Model(meshes, rows).encode() on world-space trimesh meshes.
Validate with room_bench.model.load_glb(data, final=True). The host writes room.json.
Use check [model.glb] --out NEW_DIRECTORY for training scores and comparisons.
Use propose [model.glb] to submit valid candidates. The host saves the latest accepted
proposal, otherwise your final room.glb. Keep improving until time expires.
"""
BASE_DRAFTS = """/training/drafts holds object shapes with approximate textures. They may be slightly misplaced.
Both fit and paint work on these shapes or on objects you make yourself.
"""
BASE_EXTRA = """
Additional tools (all four are optional)
{drafts}- fit NAME [--scale] moves and turns a named object to match measured depth, optionally adjusting its size.
- paint NAME bakes the real photos onto a named object and records unseen texels.
- overlaps [--fix] checks or repairs penetrations.
- physics builds convex collision children and runs gravity for three seconds.
All four accept --model INPUT.glb and --out NEW.glb.
"""
GUIDANCE = """Work with the tools on this build:
- Start by looking at every draft in /training/drafts and comparing it with the photos.
- For each large object: place its draft, run fit, then keep it or rebuild it yourself. Paint it from the photos.
- Judge each result with check and by looking at it. Never keep a result you can see is worse; undo it.
- Before your last proposal, run overlaps --fix and physics on the whole room and repair what they report.
- Write each choice to /room/choices.jsonl: object, draft kept, fitted or rebuilt, painted or not, and the reason in one line.
Leave at least 20 minutes for the whole-room steps.
This machine has little memory: keep all your running scripts together under 5 GB, or they will be stopped.
"""
REMINDER = (
    " Before your last proposal, run overlaps --fix and physics on the whole room."
    " Keep /room/choices.jsonl up to date."
)


@pytest.mark.parametrize(
    ("route", "without_drafts", "guided"),
    [("A", False, False), ("C", False, False), ("C", True, False), ("C", False, True)],
)
def test_prompts(route: Route, without_drafts: bool, guided: bool) -> None:
    assert runner.DEFAULT_MINUTES == 90
    prompt = BASE_PROMPT
    if route == "C":
        prompt += BASE_EXTRA.format(drafts="" if without_drafts else BASE_DRAFTS)
    if guided:
        prompt += GUIDANCE
    args = [
        "claude",
        "-p",
        prompt,
        "--model",
        "claude-opus-5-6",
        "--effort",
        "high",
        "--safe-mode",
        "--no-chrome",
        "--add-dir",
        "/training",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--disallowedTools",
        "mcp__*",
        "--setting-sources",
        "",
        "--settings",
        '{"disableAllHooks":true,"enabledPlugins":{}}',
        "--permission-mode",
        "dontAsk",
        "--tools",
        "Bash,Read,Write,Edit,Glob,Grep",
        "--allowedTools",
        "Bash,Read,Write,Edit,Glob,Grep",
    ]
    flags = {"guided": True} if guided else {}
    command = runner.invocation(route, 90, without_drafts=without_drafts, **flags)
    assert command == args
    follow = (
        "7.33 minutes remain. Compare the current model with the training "
        "photos, find the worst mismatch, and improve it. Keep /room/room.glb valid."
    )
    if guided:
        follow += REMINDER
    assert bridge.follow_up(command, 440, resume=True, **flags) == [
        *args[:2],
        follow,
        *args[3:],
        "--continue",
    ]
    assert bridge.follow_up(command, 440, resume=False, **flags) == [
        *args[:2],
        prompt + "\nContinue from the files in /room. " + follow,
        *args[3:],
    ]
    assert command == args


@pytest.mark.parametrize(
    ("flags", "reason"),
    [
        (["--route", "A"], "route C"),
        (["--route", "C", "--without-drafts"], "--without-drafts"),
        (["--route", "C"], "/training/drafts"),
    ],
)
def test_guided_refusals(
    room: Path,
    fake: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    reason: str,
) -> None:
    stage = runner.stage

    async def no_drafts(*args: Any, **kwargs: Any) -> Session:
        kwargs["without_drafts"] = True
        return await stage(*args, **kwargs)

    monkeypatch.setattr(runner, "stage", no_drafts)
    monkeypatch.setattr(sys, "argv", ["runner", "--guided", *flags, str(room), "--minutes", "2"])
    assert runner.main() == 1
    error = capsys.readouterr().err
    assert "--guided" in error and reason in error


def test_refusals(tmp_path: Path, room: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(ValueError, match="directory missing"):
        asyncio.run(runner.run(tmp_path / "missing", "A"))
    for minutes in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="minutes"):
            asyncio.run(runner.run(room, "A", minutes=minutes))
    with pytest.raises(ValueError, match="login required"):
        asyncio.run(runner.run(room, "C"))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").symlink_to(room / "room.json")
    with pytest.raises(ValueError, match="login required"):
        asyncio.run(runner.run(room, "A"))


@pytest.mark.parametrize(
    ("minutes", "remaining_ms", "reason"),
    [
        (10, -1, "expired"),
        (10, 40 * 60_000 - 1, "plus 30 minutes"),
        (10, 40 * 60_000, None),
        (runner.DEFAULT_MINUTES, 120 * 60_000 - 1, "plus 30 minutes"),
        (runner.DEFAULT_MINUTES, 120 * 60_000, None),
        (120, 149 * 60_000, "plus 30 minutes"),
        (120, 151 * 60_000, None),
    ],
)
def test_expiry(
    minutes: float,
    remaining_ms: int,
    reason: str | None,
    fake: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_900_000_000_000
    monkeypatch.setattr(time, "time_ns", lambda: now * 1_000_000)
    content = json.dumps(
        {"claudeAiOauth": {"accessToken": "login-fixture", "expiresAt": now + remaining_ms}}
    )
    fake.credentials.write_text(content)
    if reason is None:
        fake.require_lifetime(minutes)
    else:
        with pytest.raises(ValueError, match=reason) as exc:
            fake.require_lifetime(minutes)
        assert "login-fixture" not in str(exc.value)
    assert fake.credentials.read_text() == content


@pytest.mark.parametrize(
    "contents",
    [
        '{"claudeAiOauth":{"accessToken":"login-fixture"}}',
        '{"claudeAiOauth":{"expiresAt":"login-fixture"}}',
        '{"claudeAiOauth":{"expiresAt":true}}',
        '{"claudeAiOauth":{"expiresAt":4200000000000},"bad":"login-fixture"',
        "not JSON login-fixture",
    ],
)
def test_bad_expiry_refused_before_staging(
    room: Path,
    tmp_path: Path,
    fake: sandbox.Claude,
    contents: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake.credentials.write_text(contents)
    monkeypatch.setattr(runner, "stage", lambda *a, **kw: pytest.fail("started staging"))
    monkeypatch.setattr(
        sys, "argv", ["runner", "--route", "C", str(room), "--out", str(tmp_path / "out")]
    )
    assert runner.main() == 1
    output = capsys.readouterr()
    assert "expiry missing or malformed" in output.err
    assert "login-fixture" not in output.out + output.err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("route", ["A", "C"])
def test_builder_view(route: Route, room: Path, tmp_path: Path, fake: sandbox.Claude) -> None:
    # Inject origin-labelled names into the host input as well as the flag.
    source = room / "room.json"
    doc = json.loads(source.read_text())
    for row in doc["frames"]:
        row["id"] = "Simulated-" + row["id"]
    source.write_text(json.dumps(doc))
    (room / "drafts/box.glb").rename(room / "drafts/SIM_box.glb")
    job = prepare(room, tmp_path / "job", route)
    endpoint = tmp_path / "socket"
    endpoint.touch()
    args = sandbox.command(
        job,
        endpoint,
        runner.invocation(route, 90),
        https_socket=endpoint,
        claude=fake,
        deadline=100.0,
    )
    visible = args[args.index("--") + 1 :]
    for i, arg in enumerate(args):
        if arg == "--setenv":
            visible.extend(args[i + 1 : i + 3])
        if arg not in ("--bind", "--ro-bind", "--dev-bind"):
            continue
        src, dst = Path(args[i + 1]), Path(args[i + 2])
        visible.append(str(dst))
        if dst.parts[1] not in ("tools", "training", "room"):
            continue
        for path in src.rglob("*") if src.is_dir() else [src]:
            visible.append(str(dst / path.relative_to(src)))
            if path.suffix in (".json", ".py") or path.name == "tool":
                visible.append(path.read_text())
    assert set(json.loads((job.training / "room.json").read_bytes())) == {"frames"}
    if route == "C":
        assert (job.training / "drafts/draft-0.glb").read_bytes() == scene_bytes()
    assert all(
        not re.search(r"simulat|(?<![a-z0-9])sim(?![a-z0-9])", item, re.IGNORECASE)
        for item in visible
    )


def test_mounts_login(room: Path, tmp_path: Path, fake: sandbox.Claude) -> None:
    job = prepare(room, tmp_path / "job", "A")
    token = tmp_path / "socket"
    token.touch()
    with pytest.raises(ValueError, match="proxy"):
        sandbox.command(job, token, ["claude"], claude=fake)
    args = sandbox.command(
        job, token, runner.invocation("A", 90), claude=fake, https_socket=token, deadline=100.0
    )
    mounts = {
        args[i + 2]: (flag, Path(args[i + 1]))
        for i, flag in enumerate(args)
        if flag in ("--ro-bind", "--bind")
    }
    # Resolve the shebang through the actual read-only mounts. Some systems
    # put env outside /usr/bin and only provide a symlink there.
    target = Path("/usr/bin/env").resolve(strict=True)
    assert any(
        target.is_relative_to(src) and Path(dst) / target.relative_to(src) == target
        for dst, (flag, src) in mounts.items()
        if flag == "--ro-bind"
    ), f"missing shebang interpreter {target}"
    python = mounts["/opt/python"][1]
    assert (python / "bin/python3").resolve(strict=True).is_relative_to(python)
    assert mounts["/tools/bin/claude"] == ("--ro-bind", fake.executable)
    assert mounts[args[args.index("BASH_ENV") + 1]][0] == "--ro-bind"
    assert mounts["/tmp/.claude/.credentials.json"] == ("--ro-bind", fake.credentials)
    for _, src in mounts.values():
        if src != fake.credentials:
            assert not src.is_relative_to(fake.credentials.parents[1])
            assert not fake.credentials.is_relative_to(src)
    assert str(job.judge) not in args and "login-fixture" not in repr(args)
    assert "--unshare-all" in args and "--clearenv" in args
    assert args[args.index("ENABLE_CLAUDEAI_MCP_SERVERS") + 1] == "false"
    assert args[args.index("CLAUDE_CODE_DISABLE_ARTIFACT") + 1] == "1"


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch, fake: sandbox.Claude) -> sandbox.Claude:
    """Exercise both real watchdogs without needing user namespaces on the test host."""

    @contextmanager
    def judge(folder: Path) -> Iterator[JudgeEndpoint]:
        yield folder / "unused.sock", lambda: None

    def launch(
        job: Session,
        sock: Path,
        argv: list[str],
        *,
        https_socket: Path | None,
        claude: sandbox.Claude,
        deadline: float,
    ) -> list[str]:
        assert claude == fake and (https_socket is None or https_socket.is_socket())
        argv = argv.copy()
        argv[argv.index("claude")] = str(fake.executable)
        assert sock.parent == job.judge or sock.is_socket()
        code = f"""import sys,asyncio,os
os.environ["TEST_JUDGE"]={str(sock)!r}
os.environ["HOME"]={str(job.work.parent / "private-home")!r}
sys.path.insert(0,{str(sandbox.TOOLS)!r})
import bridge
async def skip_delay(seconds):
    assert seconds == 60
bridge.sleep=skip_delay
{getattr(launch, "timer", "")}
sys.exit(asyncio.run(bridge.supervise(sys.argv[1:],{deadline})))
"""
        return [sys.executable, "-c", code, *argv]

    monkeypatch.setattr(runner, "monitored_judge", judge)
    monkeypatch.setattr(sandbox, "command", launch)
    return fake


@pytest.mark.parametrize(
    ("setup", "status"),
    [
        ("choices.write_bytes(valid)", "saved"),
        ("pass", "missing"),
        ("choices.symlink_to('valid.jsonl')", "invalid"),
        ("choices.mkdir()", "invalid"),
        ("choices.write_bytes(b' ' * 999_999 + b'1')", "invalid"),
        ("choices.write_bytes(b' ' * 1_000_000 + b'1')", "invalid"),
        ("choices.write_bytes(valid + b'bad')", "invalid"),
        ("choices.write_bytes(bytes([34, 255, 34]))", "invalid"),
        ("choices.write_bytes(b'NaN')", "invalid"),
    ],
)
def test_guided_choices(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    setup: str,
    status: str,
) -> None:
    valid = b'{"object": "box"}\r\n\n{"painted":false}\n'
    script(
        stub,
        f"""
if "--continue" in sys.argv:
    assert sys.argv[2].endswith({REMINDER!r})
else:
    assert sys.argv[2].endswith({GUIDANCE!r})
    valid = {valid!r}
    Path("valid.jsonl").write_bytes(valid)
    choices = Path("choices.jsonl")
    {setup}
    Path("room.glb").write_bytes(data)
""",
    )
    monkeypatch.setattr(
        sys, "argv", ["runner", "--route", "C", "--guided", str(room), "--out", str(tmp_path)]
    )
    assert runner.main() == 0
    info = json.loads(capsys.readouterr().out)
    folder = Path(info.pop("output"))
    assert info == json.loads((folder / "room.json").read_bytes())["run"]
    assert info["guided"] is True and info["choices"] == status
    assert len(info["rounds"]) == 3
    assert all(r["exitCode"] == 0 for r in info["rounds"])
    target = folder / "choices.jsonl"
    if status == "saved":
        assert target.read_bytes() == valid
    else:
        assert not target.exists() and not target.is_symlink()


@pytest.fixture
def controlled_clock(
    stub: sandbox.Claude, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> sandbox.Claude:
    """Advance the watchdogs on child events. Keep subprocesses, signals and saves real."""
    interrupted = tmp_path / "interrupted"
    timer = f"""
from types import SimpleNamespace
from pathlib import Path
now=100.0
bridge.time=SimpleNamespace(monotonic=lambda:now)
async def timed_wait(task, seconds):
    global now
    if seconds>600:
        return await task
    if seconds==599:
        status = await task
        now+=120
        return status
    if seconds in (479,359):
        # Interrupt the second round of the ten-minute run, or the
        # first round of the six-minute run, with one second to flush.
        while not Path("ready").exists():
            await asyncio.sleep(0.01)
        now+=seconds
        return await asyncio.wait_for(task,0)
    assert seconds == 1
    Path({str(interrupted)!r}).touch()
    return await task
bridge.wait_for=timed_wait
"""
    monkeypatch.setattr(sandbox.command, "timer", timer, raising=False)
    now = 100.0
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now))

    async def wait(task: Coroutine[Any, Any, int], seconds: float) -> int:
        nonlocal now
        if seconds == 5400:
            return await task
        assert seconds in (360, 600)
        async with asyncio.timeout(180):
            if seconds == 600:
                status = await task
                assert interrupted.exists()
                now += 599
                return status
            # The bridge sent SIGINT to a child that ignores it. Trigger the
            # real supervisor's TimeoutError and process-group kill path.
            while not interrupted.exists():
                await asyncio.sleep(0.01)
            now += seconds
            return await asyncio.wait_for(task, 0)

    monkeypatch.setattr(runner, "wait_for", wait)
    return stub


@pytest.mark.parametrize("route", ["A", "C"])
def test_deadline(
    route: Route,
    room: Path,
    tmp_path: Path,
    controlled_clock: sandbox.Claude,
    capfd: pytest.CaptureFixture[str],
) -> None:
    script(
        controlled_clock,
        """
if "--continue" not in sys.argv:
    Path("started").touch()
    sys.exit(0)
assert Path("started").exists()
assert "8.00 minutes remain" in sys.argv[2]
def save(*args):
    Path("room.glb").write_bytes(data)
    with Path("tools.jsonl").open("a") as stream:
        stream.write('{"partial":')
    sys.exit(0)
signal.signal(signal.SIGINT,save)
Path("tools.jsonl").write_text('{"tool":"check","result":{"training":4}}\\n')
Path("ready").touch()
signal.pause()
""",
    )
    folder, info = asyncio.run(runner.run(room, route, minutes=10, out=tmp_path / "runs"))
    output = capfd.readouterr()
    assert "private-cli" not in output.out + output.err
    assert info["deadline"] and info["saved"] == "room.glb"
    report = json.loads((folder / "room.json").read_text())
    assert report["seconds"] == 599
    assert info["stopReason"] == "deadline"
    assert info["rounds"] == [{"exitCode": 0, "seconds": 120}, {"exitCode": 0, "seconds": 479}]
    assert info["failureReason"] is None
    assert report["tools"] == [{"tool": "check", "result": {"training": 4}}]
    assert report["versions"] == [] and report["run"] == info
    assert (folder / "room.glb").read_bytes() == scene_bytes()
    assert set(folder.iterdir()) == {folder / "room.glb", folder / "room.json", folder / "last.glb"}
    assert info["lastValid"] and info["lastIdentical"]
    assert (folder / "last.glb").read_bytes() == scene_bytes()


@pytest.mark.parametrize(
    ("body", "code", "sig", "reason"),
    [
        ("sys.exit(1)", 1, None, "builder exited 1 before deadline"),
        ("sys.exit(124)", 124, None, "builder exited 124 before deadline"),
        (
            "os.kill(os.getpid(),signal.SIGTERM)",
            128 + signal.SIGTERM,
            signal.SIGTERM,
            "builder received SIGTERM before deadline",
        ),
    ],
)
def test_content_free_failure(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    capfd: pytest.CaptureFixture[str],
    body: str,
    code: int,
    sig: int | None,
    reason: str,
) -> None:
    script(stub, body)
    folder, info = asyncio.run(runner.run(room, "A", out=tmp_path / "runs"))
    output = capfd.readouterr()
    saved = (folder / "room.json").read_text()
    assert "private-cli" not in saved + output.out + output.err
    assert info == json.loads(saved)["run"]
    assert info["exitCode"] == code and info["signal"] == sig
    assert info["failureReason"] == reason
    assert not info["deadline"] and info["saved"] == "scan-fallback"
    assert all(r["exitCode"] == code for r in info["rounds"])


def test_hard_stop_and_fresh_folder(
    tmp_path: Path, room: Path, controlled_clock: sandbox.Claude
) -> None:
    script(
        controlled_clock,
        """signal.signal(signal.SIGINT,signal.SIG_IGN)
Path("room.glb").write_bytes(b"truncated")
Path("tools.jsonl").write_text('{"tool":"check","result":{"training":4}}\\n')
Path("ready").touch()
signal.pause()
""",
    )
    out = tmp_path / "runs"
    first, info = asyncio.run(runner.run(room, "A", minutes=6, out=out))
    assert info["deadline"] and info["saved"] == "scan-fallback"
    report = json.loads((first / "room.json").read_bytes())
    # Prove the ignoring child really started before the host cutoff.
    assert report["tools"] == [{"tool": "check", "result": {"training": 4}}]
    assert info["failureReason"] == "no valid builder checkpoint at deadline"
    assert report["seconds"] == 360
    assert info["rounds"] == [{"exitCode": 124, "seconds": 360}]
    assert not info["lastValid"] and info["lastIdentical"] is None
    assert not (first / "last.glb").exists()
    data = (first / "room.glb").read_bytes()
    load_glb(data, final=True)
    script(controlled_clock, 'Path("room.glb").write_bytes(data)')
    second, info = asyncio.run(runner.run(room, "A", out=out))
    assert first != second and (first / "room.glb").read_bytes() == data
    assert not info["deadline"] and info["exitCode"] == 0 and info["minutes"] == 90
    assert (second / "room.glb").read_bytes() == scene_bytes()


@pytest.mark.parametrize("mid_build", [True, False])
def test_judge_exit(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mid_build: bool,
) -> None:
    @contextmanager
    def judge(private: Path) -> Iterator[JudgeEndpoint]:
        with subprocess.Popen([sys.executable, "-c", "import signal; signal.pause()"]) as process:
            try:
                pid = private / "pid"
                pid.write_text(str(process.pid))
                yield pid, process.poll
                assert process.wait(timeout=1) == -signal.SIGKILL
            finally:
                process.terminate()

    monkeypatch.setattr(runner, "monitored_judge", judge)
    monkeypatch.setattr(egress, "proxy", nullcontext)
    marker = tmp_path / "running"
    script(
        stub,
        f"""
Path("room.glb").write_bytes(data)
rounds = Path("rounds")
with rounds.open("a") as log:
    log.write("x")
if rounds.read_text() != {"x" if mid_build else "xxx"!r}:
    sys.exit(0)
if {mid_build!r}:
    child = subprocess.Popen(["/bin/sleep", "5"])
    running = [time.monotonic(), os.getppid(), os.getpid(), child.pid]
    Path({str(marker)!r}).write_text(json.dumps(running))
os.kill(int(Path(os.environ["TEST_JUDGE"]).read_text()), signal.SIGKILL)
if {mid_build!r}:
    child.wait()
""",
    )
    monkeypatch.setattr(sys, "argv", ["runner", "--route", "A", str(room), "--out", str(tmp_path)])
    assert runner.main() == int(mid_build)
    info = json.loads(capsys.readouterr().out)
    folder = Path(info.pop("output"))
    assert json.loads((folder / "room.json").read_bytes())["run"] == info
    assert info["saved"] == "room.glb" and (folder / "room.glb").read_bytes() == scene_bytes()
    if mid_build:
        start, bridge_pid, *children = json.loads(marker.read_text())
        assert time.monotonic() - start < 2
        assert info["failureReason"] == "judge received SIGKILL before deadline"
        assert info["stopReason"] == "judge-failure" and not info["deadline"]
        assert info["signal"] == signal.SIGKILL and info["exitCode"] == 137
        assert [r["exitCode"] for r in info["rounds"]] == [137]
        assert not Path(f"/proc/{bridge_pid}").exists()
        for pid in children:
            # Orphans may await reaping by the host's PID 1 outside bubblewrap.
            try:
                assert Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
            except FileNotFoundError:
                pass
    else:
        assert info["stopReason"] == "short-rounds" and info["failureReason"] is None


def test_judge_checkpoint(
    room: Path, tmp_path: Path, stub: sandbox.Claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Run the actual host judge even where the namespace test cannot run.
    monkeypatch.setattr(runner, "monitored_judge", monitored_judge)
    script(
        stub,
        """
if "--continue" in sys.argv:
    Path("room.glb").write_bytes(base64.b64decode("UPDATED"))
    sys.exit(0)
with socket.socket(socket.AF_UNIX) as connection:
    connection.connect(os.environ["TEST_JUDGE"])
    connection.sendall(data)
    connection.shutdown(socket.SHUT_WR)
    with connection.makefile("rb") as stream:
        assert json.load(stream)["kept"]
Path("room.glb").write_bytes(b"unfinished")
""".replace("UPDATED", base64.b64encode(scene_bytes(delta=0.04)).decode()),
    )
    folder, info = asyncio.run(runner.run(room, "C", out=tmp_path / "runs"))
    assert info["exitCode"] == 0 and info["saved"] == "version-1.glb", info
    report = json.loads((folder / "room.json").read_bytes())
    assert report["versions"][0]["kept"]
    assert info["lastValid"] and not info["lastIdentical"]
    assert (folder / "last.glb").read_bytes() == scene_bytes(delta=0.04)
    assert (
        (folder / "room.glb").read_bytes()
        == (folder / "version-1.glb").read_bytes()
        == scene_bytes()
    )


@pytest.mark.parametrize(("route", "guided"), [("A", False), ("C", False), ("C", True)])
def test_staged_job(
    tmp_path: Path,
    fake: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    route: Route,
    guided: bool,
) -> None:
    room = tmp_path / "simulated"
    build(room)
    expected = tmp_path / "expected"
    job = prepare(room, expected, route)
    fallback = runner.baseline((job.training / "scan.glb").read_bytes())

    def files(root: Path) -> dict[Path, bytes]:
        return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    @contextmanager
    def judge(private: Path) -> Iterator[JudgeEndpoint]:
        root = private.parent
        actual = files(root)
        (backup,) = root.glob("*.glb")
        assert actual.pop(backup.relative_to(root)) == fallback
        assert actual == files(expected)
        if guided:
            # A successful builder must not need the fallback again.
            backup.rename(tmp_path / "unused.glb")
        yield private / "unused.sock", lambda: None
        guards.undo()

    async def build_room(
        job: Session, *args: Any, **kwargs: Any
    ) -> tuple[int, float, runner.Progress]:
        if guided:
            (job.work / "room.glb").write_bytes(scene_bytes())
        return 0, 0.0, runner.Progress()

    def premature(*args: Any, **kwargs: Any) -> None:
        pytest.fail("parent decoded the room before the builder finished")

    monkeypatch.setattr(runner, "monitored_judge", judge)
    monkeypatch.setattr(egress, "proxy", nullcontext)
    monkeypatch.setattr(runner, "execute", build_room)
    monkeypatch.chdir(tmp_path)
    with monkeypatch.context() as guards:
        for module in (runner, inputs, model):
            guards.setattr(module, "load_glb", premature)
        guards.setattr(inputs, "decode", premature)
        folder, info = asyncio.run(runner.run(Path("simulated"), route, guided=guided))
    assert info["saved"] == ("room.glb" if guided else "scan-fallback")
    assert (folder / "room.glb").read_bytes() == (scene_bytes() if guided else fallback)


@pytest.mark.parametrize("broken", ["drafts", "depth", "scan", "manifest", "jpeg"])
def test_setup_error(
    room: Path, tmp_path: Path, fake: sandbox.Claude, broken: str, capfd: pytest.CaptureFixture[str]
) -> None:
    if broken == "drafts":
        (room / "drafts").rename(tmp_path / "drafts")
    elif broken == "depth":
        next(room.glob("*.raw")).write_bytes(b"bad")
    elif broken == "scan":
        (room / "scan.glb").write_bytes(b"broken")
    elif broken == "manifest":
        (room / "room.json").write_text("[]")
    else:
        jpeg = next(room.glob("*.jpg"))
        jpeg.write_bytes(jpeg.read_bytes()[:-2])
    with pytest.raises((ValueError, TypeError, OSError)) as expected:
        prepare(room, tmp_path / "expected", "C")
    with pytest.raises(type(expected.value)) as actual:
        asyncio.run(runner.run(room, "C", minutes=2, out=tmp_path / "runs"))
    assert type(actual.value) is type(expected.value)
    assert str(actual.value) == str(expected.value)
    assert "Traceback" not in capfd.readouterr().err


def test_setup_key_error(
    room: Path,
    fake: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    scan = room / "scan.glb"
    data = scan.read_bytes()
    doc = model.header(data)
    del doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
    scan.write_bytes(model.pack_glb(doc, binary_chunk(data)))
    monkeypatch.setattr(sys, "argv", ["runner", "--route", "A", str(room), "--minutes", "2"])
    assert runner.main() == 1
    assert capfd.readouterr().err == "runner: 'POSITION'\n"


def test_setup_killed(
    room: Path, tmp_path: Path, fake: sandbox.Claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    interpreter = tmp_path / "python"
    interpreter.write_text("#!/bin/sh\nkill -KILL $$\n")
    interpreter.chmod(0o700)
    monkeypatch.setattr(sys, "executable", str(interpreter))
    with pytest.raises(RuntimeError, match="room setup was killed by SIGKILL"):
        asyncio.run(runner.run(room, "A", minutes=2, out=tmp_path / "runs"))


def test_setup_cancelled(
    room: Path, tmp_path: Path, fake: sandbox.Claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    interpreter = tmp_path / "python"
    pid = tmp_path / "pid"
    interpreter.write_text(f'#!/bin/sh\necho $$ > "{pid}"\nexec sleep 30\n')
    interpreter.chmod(0o700)
    monkeypatch.setattr(sys, "executable", str(interpreter))

    async def cancel() -> None:
        task = asyncio.create_task(runner.run(room, "A", minutes=2, out=tmp_path / "runs"))
        async with asyncio.timeout(5):
            while not pid.exists():
                await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)

    asyncio.run(cancel())


def test_simulated(tmp_path: Path) -> None:
    folder = tmp_path / "generated"
    build(folder)
    with pytest.raises(FileExistsError):
        build(folder)
    a = prepare(folder, tmp_path / "a", "A")
    c = prepare(folder, tmp_path / "c", "C")
    assert not (a.training / "drafts").exists()
    assert (c.training / "drafts" / "objects.glb").is_file()
    assert (a.training / "room.json").read_bytes() == (c.training / "room.json").read_bytes()
    load_glb(runner.baseline((a.training / "scan.glb").read_bytes()), final=True)


def test_fake_traceback(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    trace_fake: None,
    capfd: pytest.CaptureFixture[str],
) -> None:
    script(stub, 'raise AssertionError("synthetic inner failure")')
    folder, info = asyncio.run(runner.run(room, "A", out=tmp_path / "runs"))
    assert info["exitCode"] == 1
    captured = capfd.readouterr()
    assert "Traceback" in captured.err and "AssertionError: synthetic inner failure" in captured.err
    assert "private-cli" not in captured.err + captured.out
    assert "synthetic inner failure" not in (folder / "room.json").read_text()
    assert not (folder / "fake-traceback.txt").exists()


def test_missing_interpreter(room: Path, tmp_path: Path, stub: sandbox.Claude) -> None:
    stub.executable.write_text("#!/missing/fake-interpreter\n")
    _, info = asyncio.run(runner.run(room, "C", out=tmp_path / "runs"))
    assert info["exitCode"] == 126
    assert info["failureReason"] == "builder executable failed to start"


def test_builder_oom_order(room: Path, tmp_path: Path, fake: sandbox.Claude) -> None:
    require_bwrap()
    job = prepare(room, tmp_path / "job", "A")
    endpoint = tmp_path / "unused"
    endpoint.touch()
    script(
        fake,
        """
scores = [Path(f"/proc/{pid}/oom_score_adj").read_text() for pid in (os.getppid(), os.getpid())]
scores.append(subprocess.check_output(["/bin/bash", "-c", '''
show='read adj </proc/self/oom_score_adj; echo "$adj"'
eval "$show"
/bin/sh -c "$show"
/bin/sh -c "$show" &
wait
'''], text=True))
Path("scores").write_text("".join(scores))
""",
    )
    args = sandbox.command(
        job,
        endpoint,
        ["/tools/bin/claude", *runner.invocation("A", 4)[1:]],
        https_socket=endpoint,
        claude=fake,
        deadline=time.monotonic() + 240,
    )
    subprocess.run(args, env={}, check=True, timeout=10)
    assert (job.work / "scores").read_text().split() == ["0", "0", "800", "800", "800"]


def test_inside_runner(room: Path, tmp_path: Path, fake: sandbox.Claude, trace_fake: None) -> None:
    require_bwrap()
    script(
        fake,
        f"""
home=Path.home()
assert home==Path("/tmp")
assert not Path({str(fake.credentials.parents[1])!r}).exists()
assert not (home/".claude.json").exists()
session=home/".claude/projects/-room/run.jsonl"
if "--continue" in sys.argv:
    assert session.read_text()=="private-session"
    assert Path("room.glb").read_bytes()==b"unfinished"
    sys.exit(0)
assert list((home/".claude").rglob("*"))==[home/".claude"/".credentials.json"]
session.parent.mkdir(parents=True)
session.write_text("private-session")
assert not list(home.rglob("transcript.jsonl"))
assert not Path("/judge").exists() and not Path("/home").exists()
assert not Path("/training/drafts").exists()
interfaces=socket.if_nameindex()
assert interfaces==[(1,"lo")],interfaces
assert Path("/run/judge.sock").is_socket()
assert os.environ["HTTPS_PROXY"]=="http://127.0.0.1:8080"
assert "ANTHROPIC_API_KEY" not in os.environ and "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ
try:
    (home/".claude"/".credentials.json").open("ab")
except OSError:
    pass
else:
    raise AssertionError("login is writable")
Path("room.glb").write_bytes(data)
proposal=subprocess.run(["propose"],capture_output=True,text=True)
assert proposal.returncode==0,(proposal.returncode,proposal.stdout,proposal.stderr)
result=json.loads(proposal.stdout)
assert result["kept"],result
Path("room.glb").write_bytes(b"unfinished")
""",
    )
    folder, info = asyncio.run(runner.run(room, "A", out=tmp_path / "runs"))
    assert info["exitCode"] == 0 and info["saved"] == "version-1.glb", info
    report = json.loads((folder / "room.json").read_text())
    assert report["versions"][0]["kept"] and report["tools"][0]["tool"] == "propose"
    assert len(info["rounds"]) >= 3 and info["stopReason"] == "short-rounds"
    assert all(r["exitCode"] == 0 for r in info["rounds"])
    assert not info["lastValid"] and info["lastIdentical"] is None
    assert {f.name for f in folder.iterdir()} == {"room.glb", "room.json", "version-1.glb"}
    assert "private-session" not in json.dumps(report)
    assert "login-fixture" not in json.dumps(report)
    assert not (fake.credentials.parent / "projects/-room/run.jsonl").exists()
    assert (
        (folder / "room.glb").read_bytes()
        == (folder / "version-1.glb").read_bytes()
        == scene_bytes()
    )


def test_large_geometry_at_small_scale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np
    from PIL import Image

    from room_bench import simulated

    # Exercise the portrait generator and a real GLB round trip without a
    # million triangles in each CI run.
    original = simulated.textured
    monkeypatch.setattr(simulated, "textured", lambda boxes: original(boxes, divisions=4, tile=24))
    folder = tmp_path / "portraits"
    build(folder, large=True)
    rows = json.loads((folder / "room.json").read_bytes())["frames"]
    assert len(rows) == 161
    first = rows[0]
    assert Image.open(folder / first["image"]).size == (768, 1024)
    assert (first["depthWidth"], first["depthHeight"]) == (192, 256)
    assert np.fromfile(folder / first["depth"], "<u2").size == 192 * 256
    scan = (folder / "scan.glb").read_bytes()
    assert binary_chunk(runner.baseline(scan)) == binary_chunk(scan)
    (surface,) = load_glb(scan).geometry()
    assert surface.texture is not None and len(surface.faces) == 36 * 4**2 + 96
    draft = load_glb((folder / "drafts/objects.glb").read_bytes())
    assert len(draft.meshes["shell"].faces) == 36 * 4**2


def scripted_clock(monkeypatch: pytest.MonkeyPatch, durations: list[int]) -> None:
    """Run the real bridge and fake CLI. Charge deterministic durations and delays."""
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: 100.0))
    timer = f"""
from types import SimpleNamespace
now=100.0
durations=iter({durations!r})
bridge.time=SimpleNamespace(monotonic=lambda:now)
async def timed_wait(task, seconds):
    global now
    status=await task
    now+=next(durations)
    return status
async def delay(seconds):
    global now
    assert seconds==60
    now+=seconds
bridge.wait_for=timed_wait
bridge.sleep=delay
"""
    monkeypatch.setattr(sandbox.command, "timer", timer, raising=False)


@pytest.mark.parametrize(("route", "without_drafts"), [("A", False), ("C", False), ("C", True)])
def test_continue_short_rounds(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    route: Route,
    without_drafts: bool,
) -> None:
    durations = [59, 60, 1, 2, 3]
    scripted_clock(monkeypatch, durations)
    script(
        stub,
        f"""
model=Path("room.glb")
if model.exists():
    assert model.read_bytes()==data
    assert "--continue" in sys.argv
    assert "training photos" in sys.argv[2] and "worst" in sys.argv[2]
    assert "improve" in sys.argv[2] and "room.glb valid" in sys.argv[2]
    assert "/training/drafts" not in sys.argv[2]
else:
    assert "--continue" not in sys.argv
    assert ("draft" in sys.argv[2].lower())=={route == "C" and not without_drafts!r}
    model.write_bytes(data)
    Path("choices.jsonl").write_text("{{}}")
""",
    )
    login = stub.credentials.read_bytes()
    folder, info = asyncio.run(
        runner.run(room, route, minutes=10, out=tmp_path / "runs", without_drafts=without_drafts)
    )
    assert info["stopReason"] == "short-rounds" and info["exitCode"] == 0
    assert info["rounds"] == [{"seconds": n, "exitCode": 0} for n in durations]
    assert info["guided"] is False and "choices" not in info
    assert stub.credentials.read_bytes() == login
    assert not (stub.credentials.parent / "projects/-room").exists()
    saved = (folder / "room.json").read_text()
    assert json.loads(saved)["run"] == info
    assert not any(
        key in saved
        for key in ("private-session", "login-fixture", "private-cli", "Compare the current model")
    )
    assert {p.name for p in folder.iterdir()} == {"room.glb", "room.json", "last.glb"}


def test_no_session_fallback(
    room: Path, tmp_path: Path, stub: sandbox.Claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripted_clock(monkeypatch, [120, 1])
    script(
        stub,
        """
assert "--continue" not in sys.argv and "draft" not in sys.argv[2].lower()
if Path("room.glb").exists():
    assert "3.00 minutes remain" in sys.argv[2]
    assert "Continue from the files in /room" in sys.argv[2]
    assert "paint NAME" in sys.argv[2]
Path("room.glb").write_bytes(data)
""",
        persist=False,
    )
    _, info = asyncio.run(
        runner.run(room, "C", minutes=5, out=tmp_path / "runs", without_drafts=True)
    )
    assert info["rounds"] == [{"seconds": 120, "exitCode": 0}, {"seconds": 1, "exitCode": 0}]
    assert info["stopReason"] == "insufficient-time" and info["failureReason"] is None


def test_no_first_round(
    room: Path, tmp_path: Path, stub: sandbox.Claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "command", lambda *a, **kw: pytest.fail("launched a builder"))
    folder, info = asyncio.run(runner.run(room, "A", minutes=2, out=tmp_path / "runs"))
    assert info["rounds"] == [] and info["stopReason"] == "insufficient-time"
    assert info["saved"] == "scan-fallback" and not info["lastValid"]
    load_glb((folder / "room.glb").read_bytes(), final=True)


@pytest.mark.parametrize(
    ("codes", "minutes", "reason"),
    [
        ([7, 7, 7, 7], 10, "retry-limit"),
        ([7, 7, 7, 0, 7, 7, 7, 7], 20, "retry-limit"),
        ([7, 0], 5, "insufficient-time"),
        ([7], 4, "insufficient-time"),
    ],
)
def test_retry_budget(
    room: Path,
    tmp_path: Path,
    stub: sandbox.Claude,
    monkeypatch: pytest.MonkeyPatch,
    codes: list[int],
    minutes: int,
    reason: str,
) -> None:
    scripted_clock(monkeypatch, [60] * len(codes))
    script(
        stub,
        f"""
codes={codes!r}
step=Path("step")
i=int(step.read_text()) if step.exists() else 0
if i:
    remaining={minutes}-i-codes[:i].count(7)
    assert f"{{remaining:.2f}} minutes remain" in sys.argv[2]
    assert "--continue" in sys.argv
step.write_text(str(i+1))
Path("room.glb").write_bytes(data)
sys.exit(codes[i])
""",
    )
    folder, info = asyncio.run(runner.run(room, "A", minutes=minutes, out=tmp_path / "runs"))
    assert info["rounds"] == [{"seconds": 60, "exitCode": c} for c in codes]
    assert info["stopReason"] == reason and info["exitCode"] == codes[-1]
    assert info["failureReason"] == ("builder exited 7 before deadline" if codes[-1] else None)
    assert (folder / "last.glb").read_bytes() == scene_bytes()
