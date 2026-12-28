import base64
import gzip
import hashlib
import io
import json
import netrc
import ssl
import struct
import sys
import tarfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import httpx
import moderngl
import numpy as np
import pytest
from PIL import Image

from agent import judge, rendering
from agent.geometry import Frame
from agent.rendering import Geometry
from agent.scene_parts import Scene
from worldops import check, save
from worldops.cli import main
from worldops.client import KitError, Place, Row

KEY = "wo_pk_" + "k" * 43
PLACE = "890af655-6865-43fd-baaa-e3b8b0ed43ea"
RUN = "ed1e49fb-9741-419a-8e5f-f7140ea97b8c"
POSE = [0, 0, 0, 0, 0, 0, 1]
K = [1, 1, 0.5, 0.5]
GRID = struct.pack("<4H", 1000, 1000, 1000, 1000)
TRI = b"".join(struct.pack("<3f4B", x, y, -1, 1, 2, 3, 255) for x, y in [(-1, -1), (1, -1), (0, 1)])
ENCODED = base64.b64encode(TRI).decode()
PART = {"pose": POSE, "size": [1, 2, 3], "color": 123}
BOX = {"key": "chair", "name": "Chair", "stage": "big", "parts": [PART], "movable": True}


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Row]] = []
        self.requests: list[tuple[str, str | None]] = []
        self.url = ""
        self.run_requests: list[tuple[str, str, Row | None]] = []
        self.upload = b""
        self.mesh = TRI
        self.tunnels: list[str] = []
        self.fault = ""
        self.frame_changes: Row = {}
        self.list_changes: Row = {}
        self.header = ""
        self.picture(held=False)

    def picture(self, *, held: bool) -> None:
        out = io.BytesIO()
        Image.new("RGB", (16, 12), (10, 20, 30)).save(out, "JPEG")
        header = struct.pack("<4sHH4f", b"T2KF", 2, 2, *K)
        for i in range(256):
            self.jpg = out.getvalue() + bytes([i])
            self.digest = hashlib.sha256(header + GRID + self.jpg).digest()
            if (self.digest[0] % 4 == 0) == held:
                return
        raise AssertionError("missing synthetic split")

    def result(self, name: str, args: Row) -> Row:
        prefix = f"{self.url}/bucket/scenes/{PLACE}/mcp"
        match name:
            case "place_summary":
                return {
                    "place": {"id": PLACE, "name": KEY},
                    "agentEnabled": True,
                    "frames": {"training": 2, "heldOut": 1},
                }
            case "list_frames":
                cursor = args["cursor"]
                return {
                    "frames": [
                        {
                            "id": "a" if cursor == 0 else "b",
                            "pose": POSE,
                            "createdAt": "now",
                            **self.list_changes,
                        }
                    ],
                    "nextCursor": 42 if cursor == 0 else None,
                }
            case "get_frame":
                version = 42 if args["id"] == "a" else 52
                root = f"{prefix}/frames/{version}"
                return {
                    "id": args["id"],
                    "pose": POSE,
                    "createdAt": "now",
                    "image": {"width": 16, "height": 12, "url": root + "/image.jpg?sig=temp"},
                    "depth": {"width": 2, "height": 2, "url": root + "/depth.u16?sig=temp"},
                    "intrinsics": {"normalized": K},
                    **self.frame_changes,
                }
            case "get_photo_mesh":
                return {
                    "level": {"id": "mesh", "url": prefix + "/mesh/88.glb"},
                    "levels": [],
                    "format": "GLB",
                }
            case "get_current_model":
                return {
                    "version": 3,
                    "objects": [
                        {
                            **BOX,
                            "meshFormat": "triangles-v1",
                            "meshBase64": base64.b64encode(self.mesh).decode(),
                            "hasMesh": True,
                            "meshPath": "/private",
                            "elementId": "obj:chair",
                            "offset": POSE,
                            "box": {},
                            "hidden": False,
                        }
                    ],
                }
            case "propose_model":
                return {
                    "committed": True,
                    "version": 4,
                    "score": {"psnr": 31},
                    "meshBase64": ENCODED,
                }
            case "get_feedback":
                return {"run": RUN, "worstRegions": [{"psnr": 20}], "overlays": []}
            case "log_step":
                return {"logged": True}
        raise AssertionError(name)


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Fake]:
    fake = Fake()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def reply(self, data: bytes, kind: str = "application/json", status: int = 200) -> None:
            fake.requests.append((self.path, self.headers.get("Authorization")))
            self.send_response(status)
            self.send_header("Content-Type", kind)
            if fake.header and "image.jpg" in self.path:
                self.send_header("X-Keyframe-SHA256", fake.header)
            self.end_headers()
            self.wfile.write(data)

        def run_reply(self, body: Row | None) -> None:
            fake.run_requests.append((self.command, self.path, body))
            if fake.fault == "http":
                self.reply(KEY.encode(), status=401)
            elif fake.fault == "no_run":
                self.reply(json.dumps({"code": "no_run", "message": KEY}).encode(), status=404)
            elif self.path == "/api/v1/agent/run":
                self.reply(
                    json.dumps(
                        {
                            "id": RUN,
                            "route": "computer",
                            "status": "running",
                            "reason": None,
                            "capMicrousd": 5000000,
                            "spentMicrousd": 100000,
                        }
                    ).encode()
                )
            elif self.path.endswith("/beat"):
                stop = fake.fault == "stop"
                self.reply(
                    json.dumps({"stop": stop, "reason": "cancelled" if stop else None}).encode()
                )
            else:
                self.reply(json.dumps({"url": fake.url + "/signed"}).encode())

        def do_CONNECT(self) -> None:
            fake.tunnels.append(self.path)
            self.reply(b"", status=403)

        def do_GET(self) -> None:
            if self.path == "/api/v1/agent/run":
                self.run_reply(None)
                return
            if fake.fault == "redirect":
                self.send_response(302)
                self.send_header("Location", fake.url + "/held")
                self.end_headers()
                return
            data = (
                fake.jpg
                if "image.jpg" in self.path
                else GRID
                if "depth.u16" in self.path
                else b"glTF"
            )
            self.reply(data, "application/octet-stream")

        def do_PUT(self) -> None:
            fake.upload = self.rfile.read(int(self.headers["Content-Length"]))
            self.reply(b"")

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path in ("/api/v1/agent/run/save", "/api/v1/agent/run/beat"):
                self.run_reply(body)
                return
            if fake.fault == "http":
                self.reply(KEY.encode(), status=401)
                return
            assert self.path == "/api/v1/mcp" and body["method"] == "tools/call"
            assert self.headers["MCP-Protocol-Version"] == "2025-06-18"
            params = body["params"]
            name, args = params["name"], params["arguments"]
            fake.calls.append((name, args))
            if fake.fault == "tool" or fake.fault == name:
                error = {"error": {"code": "not_found", "message": KEY + ENCODED}}
                result = {"isError": True, "content": [{"type": "text", "text": json.dumps(error)}]}
            else:
                result = {"isError": False, "structuredContent": fake.result(name, args)}
            message = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
            if name == "propose_model":
                assert "text/event-stream" in self.headers["Accept"]
                data = ': judging\n\ndata: {"method":"notifications/progress"}\n\n'
                if fake.fault != "disconnect":
                    data += f"event: message\ndata: {message}\n\n"
                self.reply(data.encode(), "text/event-stream; charset=utf-8")
            else:
                self.reply(message.encode())

    monkeypatch.chdir(tmp_path)
    for name in (
        "ALL_PROXY",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
    ):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("WORLDOPS_PLACE_KEY", KEY)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        fake.url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("WORLDOPS_URL", fake.url)
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield fake
        finally:
            server.shutdown()
            thread.join()
    for path, auth in fake.requests:
        assert auth == (f"Bearer {KEY}" if path.startswith("/api/v1/") else None)


def invoke(capsys: pytest.CaptureFixture[str], *args: str, ok: bool = True) -> Row:
    status = main([*args, "--verbose"])
    stdout, stderr = capsys.readouterr()
    assert KEY not in stdout + stderr
    assert ENCODED not in stdout + stderr
    assert status == (0 if ok else 1), (stdout, stderr)
    if not ok:
        assert not stdout and stderr
        return {}
    result: Row = json.loads(stdout)
    return result


def test_pull_propose_round_trip(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    api.header = api.digest.hex()
    assert invoke(capsys, "pull")["training"] == 2
    assert api.calls[1:5] == [
        ("list_frames", {"cursor": 0, "limit": 50}),
        ("list_frames", {"cursor": 42, "limit": 50}),
        ("get_frame", {"id": "a"}),
        ("get_frame", {"id": "b"}),
    ]
    assert api.calls[-1] == ("get_current_model", {"includeMeshes": True})
    assert Path("training/000.jpg").read_bytes() == api.jpg
    assert Path("training/001.u16").read_bytes() == GRID
    assert Path("training/photo.glb").read_bytes() == b"glTF"
    index = Path("training/index.json").read_text()
    assert "sig=temp" not in index and json.loads(index)["frames"][0]["pose"] == POSE
    assert Path("chair.tri").read_bytes() == TRI
    assert ENCODED not in Path("scene.json").read_text()
    scene = Scene.load()
    scene.import_scan(refs=["a"], folder=Path("training"))
    scene.save()
    result = invoke(capsys, "propose")
    assert result["committed"] and result["version"] == 4
    name, args = api.calls.pop()
    assert name == "propose_model"
    chair, photo = args["objects"]
    assert chair["meshBase64"] == ENCODED and chair["movable"]
    assert "offset" not in chair and "meshPath" not in chair
    assert len(chair["bounds"]) == 6 and chair["parts"]
    assert photo["meshFormat"] == "photo-v1"


def test_check_training_only(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    api.fault = "get_photo_mesh"
    assert not invoke(capsys, "pull")["photoMesh"]
    count = len(api.requests)
    refs = []

    def render(scene: list[Geometry], frame: Frame) -> tuple[np.ndarray, np.ndarray]:
        refs.append(frame.ref)
        assert frame.k == (16, 12, 8, 6)
        assert len(scene[-1].faces) == 1
        return frame.image.copy(), np.full((12, 16), 1025, dtype="f4")

    monkeypatch.setattr(judge, "render", render)
    monkeypatch.setattr(check, "local_distance", lambda: lambda a, b: 0.125)
    metrics = invoke(capsys, "check")["metrics"]
    assert metrics == {"psnr": 120.0, "depthMm": 25.0, "lpips": 0.125}
    assert refs == ["a", "b"]
    with Image.open("training/checks/001.png") as image:
        assert image.size == (32, 12)
    monkeypatch.setattr(check, "local_distance", lambda: None)
    assert invoke(capsys, "check")["metrics"]["lpips"] is None
    assert len(api.requests) == count


@pytest.mark.parametrize(
    "fault",
    [
        "list",
        "id",
        "held",
        "split",
        "link",
        "header",
        "malformed",
        "hash",
        "held_digest",
        "asset",
        "redirect",
    ],
)
def test_refuse_unsafe_pull(api: Fake, capsys: pytest.CaptureFixture[str], fault: str) -> None:
    match fault:
        case "list":
            api.list_changes["held"] = True
        case "id":
            api.frame_changes["id"] = "unlisted"
        case "held":
            api.frame_changes["heldOut"] = True
        case "split":
            api.frame_changes["split"] = "held-out"
        case "link":
            api.frame_changes["image"] = {"url": api.url + "/scenes/another/agent/judge/held"}
        case "header":
            api.header = "01" * 32
        case "malformed":
            api.header = "01"
        case "hash":
            api.frame_changes["sha256"] = "01" * 32
        case "held_digest":
            api.picture(held=True)
            api.header = api.digest.hex()
        case "asset":
            api.frame_changes["depth"] = {
                "width": 2,
                "height": 2,
                "sha256": "ff" * 32,
                "url": api.url + f"/scenes/{PLACE}/mcp/frames/42/depth.u16",
            }
        case "redirect":
            api.fault = fault
    invoke(capsys, "pull", ok=False)
    assert not Path("training").exists() and not Path("scene.json").exists()
    assert not any("held" in path for path, _ in api.requests)
    if fault in ("list", "id", "held", "split", "link"):
        assert all(path == "/api/v1/mcp" for path, _ in api.requests)
    if fault == "list":
        assert all(name != "get_frame" for name, _ in api.calls)


def test_status_log_feedback(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    assert invoke(capsys, "status") == {
        "id": RUN,
        "route": "computer",
        "status": "running",
        "reason": None,
        "capMicrousd": 5000000,
        "spentMicrousd": 100000,
    }
    assert api.run_requests == [("GET", "/api/v1/agent/run", None)]
    assert invoke(capsys, "log", "two chairs")["logged"]
    assert invoke(capsys, "feedback")["run"] == RUN
    assert api.calls == [
        ("log_step", {"note": "two chairs"}),
        ("get_feedback", {}),
    ]


def test_errors_do_not_echo(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    for fault in ("http", "tool"):
        api.fault = fault
        invoke(capsys, "feedback", ok=False)
    api.calls.clear()
    for args in [(KEY,), ("status", KEY), ("log", KEY), ("log", "a" * 161)]:
        invoke(capsys, *args, ok=False)
    assert api.calls == []


@pytest.mark.parametrize("fault", ["tool", "disconnect"])
def test_never_retry_proposal(api: Fake, capsys: pytest.CaptureFixture[str], fault: str) -> None:
    api.fault = fault
    Path("scene.json").write_text(json.dumps([BOX]))
    invoke(capsys, "propose", ok=False)
    assert len(api.calls) == 1


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate",
        "parts",
        "hint",
        "size",
        "pose",
        "inline",
        "truncated",
        "nan",
        "oversize",
        "total",
        "escape",
        "photo",
        "name",
    ],
)
def test_invalid_proposal_stays_local(
    api: Fake, capsys: pytest.CaptureFixture[str], fault: str
) -> None:
    obj: Row = dict(BOX)
    rows = [obj]
    match fault:
        case "duplicate":
            rows.append(obj)
        case "parts":
            obj["parts"] = []
        case "hint":
            obj["material"] = "paper"
        case "size":
            obj["parts"] = [{**PART, "size": [1, -1, 1]}]
        case "pose":
            obj["parts"] = [{**PART, "pose": [0] * 7}]
        case "name":
            obj["name"] = "x" * 161
        case "inline":
            obj["meshBase64"] = ENCODED
        case _:
            obj.pop("parts")
            obj["mesh"] = "bad.tri"
            data = TRI
            if fault == "truncated":
                data = TRI[1:]
            elif fault == "nan":
                data = struct.pack("<f", float("nan")) + TRI[4:]
            elif fault == "oversize":
                data = TRI * 20834
            elif fault == "total":
                data = TRI * 20000
                rows = [{**obj, "key": str(i)} for i in range(4)]
            elif fault == "escape":
                obj["mesh"] = "../bad.tri"
            elif fault == "photo":
                obj["meshFormat"] = "photo-v1"
            Path("bad.tri").write_bytes(data)
    Path("scene.json").write_text(json.dumps(rows))
    invoke(capsys, "propose", ok=False)
    assert not api.requests


def test_save(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(Path("private").resolve()))
    for name in [
        "training/0.jpg",
        ".env",
        ".claude.json",
        ".claude/.credentials.json",
        "private/login",
        "credentials.json",
        ".codex/auth.json",
    ]:
        path = Path(name)
        path.parent.mkdir(exist_ok=True)
        path.write_text("fake-login")
    Path("link").symlink_to(".env")
    Path("scene.json").write_text("[]")
    Path("notes.md").write_text("draft")
    assert invoke(capsys, "save")["savedBytes"] == len(api.upload)
    assert api.run_requests == [("POST", "/api/v1/agent/run/save", {"sizeBytes": len(api.upload)})]
    assert not api.calls
    assert api.requests[-1] == ("/signed", None)
    with tarfile.open(fileobj=io.BytesIO(api.upload), mode="r:gz") as archive:
        assert set(archive.getnames()) == {"scene.json", "notes.md"}
        file = archive.extractfile("notes.md")
        assert file and file.read() == b"draft"


def test_save_failures(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    Path("notes.md").write_text("safe")
    monkeypatch.setattr(save, "LIMIT", 20)
    invoke(capsys, "save", ok=False)
    assert not api.requests


def test_held_digest_in_list_prevents_frame_call(
    api: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    api.list_changes["keyframeSha256"] = "00" * 32
    invoke(capsys, "pull", ok=False)
    assert [name for name, _ in api.calls] == ["place_summary", "list_frames"]


def test_failed_refresh_preserves_previous_files(
    api: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    invoke(capsys, "pull")
    Path("scene.json").write_text(json.dumps([BOX]))
    old = Path("training/000.jpg").read_bytes()
    api.picture(held=True)
    api.header = api.digest.hex()
    invoke(capsys, "pull", ok=False)
    assert Path("training/000.jpg").read_bytes() == old
    assert json.loads(Path("scene.json").read_bytes()) == [BOX]
    assert not list(Path(".").glob(".worldops-*"))


def test_place_key_is_required(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WORLDOPS_PLACE_KEY")
    invoke(capsys, "status", ok=False)
    assert not api.requests


def test_no_verbose_flag(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    for fault in ("", "http", "tool"):
        api.fault = fault
        assert main(["pull"]) == int(bool(fault))
        stdout, stderr = capsys.readouterr()
        assert KEY not in stdout + stderr
        assert "MCP place_summary" not in stderr


def test_malformed_url_does_not_echo_key(
    api: Fake, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WORLDOPS_URL", f"{api.url}:{KEY}")
    invoke(capsys, "status", ok=False)
    assert not api.requests


@pytest.mark.parametrize("fault,expected", [("http", "stop"), ("no_run", "no_run")])
def test_run_errors_are_terminal(
    api: Fake, capsys: pytest.CaptureFixture[str], fault: str, expected: str
) -> None:
    api.fault = fault
    for command in ("status", "save"):
        assert main([command, "--verbose"]) == 1
        stdout, stderr = capsys.readouterr()
        assert not stdout and KEY not in stderr
        assert stderr.splitlines()[-1] == expected
    with httpx.Client(trust_env=False) as http, pytest.raises(KitError, match=f"^{expected}$"):
        Place(http, False).beat("running")
    assert [path for path, _ in api.requests] == [
        "/api/v1/agent/run",
        "/api/v1/agent/run/save",
        "/api/v1/agent/run/beat",
    ]
    assert not api.upload
    if fault == "no_run":
        assert invoke(capsys, "pull")["training"] == 2
        assert invoke(capsys, "propose")["committed"]
        assert invoke(capsys, "feedback")["run"] == RUN
        assert invoke(capsys, "log", "training")["logged"]
        assert len(api.run_requests) == 3


def test_beat_reports_state_and_obeys_stop(api: Fake) -> None:
    with httpx.Client(trust_env=False) as http:
        place = Place(http, False)
        assert place.beat("running") == {"stop": False, "reason": None}
        api.fault = "stop"
        assert place.beat("paused", "plan_limit") == {"stop": True, "reason": "cancelled"}
    assert api.run_requests == [
        ("POST", "/api/v1/agent/run/beat", {"state": "running"}),
        ("POST", "/api/v1/agent/run/beat", {"state": "paused", "reason": "plan_limit"}),
    ]


@pytest.mark.parametrize("changed", ["scene.json", "chair.tri", "deleted"])
def test_pull_protects_the_whole_local_model(
    api: Fake, capsys: pytest.CaptureFixture[str], changed: str
) -> None:
    invoke(capsys, "pull")
    if changed == "deleted":
        Path("chair.tri").unlink()
    else:
        Path(changed).write_bytes(b"unproposed")
    scene = Path("scene.json").read_bytes()
    mesh = Path("chair.tri").read_bytes() if changed != "deleted" else None
    api.mesh = TRI * 2
    for _ in range(2):
        result = invoke(capsys, "pull")
        assert Path("scene.json").read_bytes() == scene
        assert (Path("chair.tri").read_bytes() if Path("chair.tri").exists() else None) == mesh
        assert result["preservedLocal"] and result["model"] == "training/current/scene.json"
        server = Path(result["model"])
        assert (server.parent / json.loads(server.read_bytes())[0]["mesh"]).read_bytes() == api.mesh
    result = invoke(capsys, "pull", "--replace")
    assert not result["preservedLocal"] and result["model"] == "scene.json"
    assert Path("chair.tri").read_bytes() == api.mesh
    assert json.loads(Path("scene.json").read_bytes())[0]["key"] == "chair"
    api.mesh = TRI
    assert not invoke(capsys, "pull")["preservedLocal"]
    assert Path("chair.tri").read_bytes() == TRI


@pytest.mark.parametrize("existing", ["scene.json", "chair.tri"])
def test_first_pull_preserves_existing_files(
    api: Fake, capsys: pytest.CaptureFixture[str], existing: str
) -> None:
    Path(existing).write_text("local")
    result = invoke(capsys, "pull")
    assert Path(existing).read_text() == "local"
    assert result["preservedLocal"]
    assert Path("training/current/scene.json").exists()


def test_pull_tracks_model_hashes(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    invoke(capsys, "pull")
    index = json.loads(Path("training/index.json").read_bytes())
    assert index["modelHashes"] == {
        name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
        for name in ("scene.json", "chair.tri")
    }
    invoke(capsys, "propose", "--replace", ok=False)
    assert all(name != "propose_model" for name, _ in api.calls)


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_render_context(platform: str, monkeypatch: pytest.MonkeyPatch) -> None:
    create = Mock()
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(moderngl, "create_context", create)
    assert rendering._context() is create.return_value
    if platform == "linux":
        create.assert_called_once_with(standalone=True, backend="egl")
    else:
        create.assert_called_once_with(standalone=True)


def test_save_skips_only_key_files(api: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    Path("notes.md").write_text("a" * (128 * 1024 - 4) + KEY)
    Path("scripts").mkdir()
    Path("scripts/debug.txt").write_text(KEY)
    Path(f"secret-{KEY}").write_text("sensitive name")
    Path("scene.json").write_text("[]")
    result = invoke(capsys, "save")
    assert sorted(result["skipped"]) == ["notes.md", "scripts/debug.txt", "secret-[redacted]"]
    with tarfile.open(fileobj=io.BytesIO(api.upload), mode="r:gz") as archive:
        assert archive.getnames() == ["scene.json"]
    assert KEY.encode() not in gzip.decompress(api.upload)


def test_https_proxy_and_bypass(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", api.url)
    monkeypatch.setenv("WORLDOPS_URL", api.url.replace("http:", "https:"))
    invoke(capsys, "status", ok=False)
    assert not api.tunnels
    monkeypatch.delenv("NO_PROXY")
    invoke(capsys, "status", ok=False)
    assert api.tunnels == [api.url.removeprefix("http://")]


@pytest.mark.parametrize("bundle", ["SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"])
def test_custom_certificates(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, bundle: str
) -> None:
    path = str(Path("fake-ca.pem").resolve())
    monkeypatch.setenv(bundle, path)
    context = Mock(return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    monkeypatch.setattr(ssl, "create_default_context", context)
    invoke(capsys, "status")
    context.assert_any_call(cafile=path)


def test_netrc_never_supplies_auth(
    api: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    credentials = Path(".netrc").resolve()
    credentials.write_text("machine 127.0.0.1 login local password fake\n")
    credentials.chmod(0o600)
    monkeypatch.setenv("HOME", str(Path.cwd()))
    monkeypatch.setenv("NETRC", str(credentials))
    lookup = Mock(side_effect=AssertionError("unexpected netrc lookup"))
    monkeypatch.setattr(netrc, "netrc", lookup)
    invoke(capsys, "pull")
    invoke(capsys, "save")
    lookup.assert_not_called()
    assert any(path.endswith("/signed") and not auth for path, auth in api.requests)


def test_pull_leaves_the_guides_where_agents_look(
    api: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("CLAUDE.md").write_text("my own rules")
    invoke(capsys, "pull")
    assert "scene.json" in Path("AGENTS.md").read_text(encoding="utf-8")
    assert Path("CLAUDE.md").read_text() == "my own rules"
