"""release_check against a tiny stand-in API: open, locked and leaking."""

import importlib.util
import json
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "release_check", Path(__file__).resolve().parents[1] / "release_check.py"
)
assert SPEC and SPEC.loader
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

PLACE, CAPTURE = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
SITE = "33333333-3333-4333-8333-333333333333"


@pytest.fixture
def api(request, monkeypatch):
    monkeypatch.setenv("API_WRITE_TOKEN", "operator-key")
    monkeypatch.setenv("PHONE_API_TOKEN", "phone-key")
    monkeypatch.setattr(check, "SIM_POLL_S", 0)
    leaks, polls = request.param, []

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            path = self.path.removeprefix("/api/v1").split("?")[0]
            key = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            known = key in ("operator-key", "phone-key")
            self.server.wrong_keys += bool(key) and not known
            limited = self.server.wrong_keys > 4  # four lists, then the exact ids
            status = 429 if key and limited else 200 if known or path == leaks else 401
            if status == 200 and path.endswith(("/model.glb", "/splat.ply")):
                self.send_response(307)
                self.send_header("Location", "http://127.0.0.1:9/never-followed")
                self.end_headers()
                return
            if path.endswith("/sim/manifest"):
                polls.append(path)
                if len(polls) == 1:
                    status = 404
            rows = {
                f"/scenes/{PLACE}/sim/manifest": {"code": "sim_pending"},
                f"/scenes/{PLACE}/activity": {"spans": [], "sensors": []},
                f"/scenes/{PLACE}/agent/options": {
                    "options": [{"route": "claude", "available": True, "reason": None}]
                },
                "/scenes": [{"id": PLACE}],
                "/captures": [{"id": CAPTURE}],
                "/sites": [{"id": SITE}],
            }
            body = json.dumps(rows.get(path, {})).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = reply

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.wrong_keys = 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.mark.parametrize("api", [None], indirect=True)
def test_a_locked_api_with_every_place_open_passes(api, capsys):
    assert check.main(["--api", api, "--check", "access"]) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out and "1 places" in out
    # The log is public.
    assert PLACE not in out and CAPTURE not in out and "key-" not in out


@pytest.mark.parametrize("api", ["/captures"], indirect=True)
def test_a_list_open_to_strangers_fails(api, capsys):
    assert check.main(["--api", api, "--check", "before"]) == 0
    assert check.main(["--api", api, "--check", "access"]) == 1
    assert "FAIL none key /captures: 200" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("api", "what"),
    [
        (f"/captures/{CAPTURE}", "uploads /"),
        (f"/captures/{CAPTURE}/model.glb", "uploads /model.glb"),
        (f"/captures/{CAPTURE}/splat.ply", "uploads /splat.ply"),
        (f"/sites/{SITE}", "sites /"),
    ],
    indirect=["api"],
)
def test_one_exact_id_open_to_strangers_fails(api, what, capsys):
    assert check.main(["--api", api, "--check", "access"]) == 1
    assert f"FAIL none key by exact id, {what}: " in capsys.readouterr().out


def test_production_opens_nothing_by_exact_id():
    """Real ids are in this public repository's history, so compat would open them."""
    fly = tomllib.loads((Path(__file__).resolve().parents[2] / "fly.toml").read_text())
    assert fly["env"]["SCAN_LOCKDOWN"] == "full"


@pytest.mark.parametrize("api", [None], indirect=True)
def test_a_place_is_asked_again_until_its_physics_is_ready(api, capsys):
    assert check.main(["--api", api, "--check", "sim"]) == 0
    assert "robot physics of 1 places: {'200 ready': 1}" in capsys.readouterr().out


@pytest.mark.parametrize("api", [None], indirect=True)
def test_a_missing_page_fails(api, capsys):
    args = ["--api", api, "--web", api, "--globe", api, "--check", "web"]
    assert check.main(args) == 1
    assert "FAIL page /privacy: 401" in capsys.readouterr().out


@pytest.fixture
def sites(monkeypatch):
    """The website, the globe site and the API in one: two hosts by path prefix."""
    monkeypatch.setenv("API_WRITE_TOKEN", "operator-key")
    monkeypatch.setenv("PHONE_API_TOKEN", "phone-key")
    state = {"script": "places()", "location": "{globe}{path}"}

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            globe = f"http://127.0.0.1:{self.server.server_port}/globe"
            status, headers, body = 200, {"Content-Type": "text/html"}, "<title>Places</title>"
            if self.command == "OPTIONS":
                headers["Access-Control-Allow-Origin"] = self.headers["Origin"]
            elif self.path.startswith("/api/v1/"):
                status = 200 if self.path.endswith("/health") else 401
            elif self.path == "/app/places.js" or self.path == "/places.js":
                body = state["script"]
            elif self.path.startswith("/app/"):
                path = self.path.removeprefix("/app").removesuffix(".html")
                if path in check.MOVED:
                    status = 302
                    headers["Location"] = state["location"].format(globe=globe, path=path)
                elif path == "/neon-auth/get-session":
                    body = "null"
                elif path.startswith("/neon-auth/"):
                    status = 404
                elif path == "/scene":
                    body += '<script src="/places.js"></script>'
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode())

        do_GET = do_OPTIONS = reply

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    args = ["--api", base, "--web", base + "/app", "--globe", base + "/globe", "--check", "web"]
    yield state, args
    server.shutdown()


def test_the_website_and_the_globe_site_apart_pass(sites, capsys):
    _, args = sites
    assert check.main(args) == 0, capsys.readouterr().out


def test_a_link_to_the_globe_site_fails(sites, capsys):
    state, args = sites
    state["script"] = 'link("/view.html")'
    assert check.main(args) == 1
    assert "FAIL page /scene names no globe page: view.html" in capsys.readouterr().out


def test_an_old_link_that_goes_elsewhere_fails(sites, capsys):
    state, args = sites
    state["location"] = "/scene"
    assert check.main(args) == 1
    assert "FAIL old link /view.html: 302 to /scene" in capsys.readouterr().out


GLB = b"glTF" + (2).to_bytes(4, "little") + (20).to_bytes(4, "little") + b"12345678"


@pytest.mark.parametrize("api", [None], indirect=True)
@pytest.mark.parametrize(("stored", "result"), [(GLB, 0), (GLB[:-1], 1), (b"", 1)])
def test_every_shown_model_must_download_whole(api, monkeypatch, capsys, stored, result):
    snapshot = {
        "elements": [
            {"class": "mesh-lod", "version": 7},
            {"class": "keyframe", "version": 8},
        ]
    }
    get, asked = check.Release.get, []
    monkeypatch.setattr(
        check.Release,
        "get",
        lambda self, path, who: (
            (200, snapshot) if path.endswith("/snapshot") else get(self, path, who)
        ),
    )
    monkeypatch.setattr(
        check.Release, "model", lambda self, path: (asked.append(path), (200, stored))[1]
    )
    assert check.main(["--api", api, "--check", "models"]) == result
    assert asked == [f"/scenes/{PLACE}/previews/7"]
    out = capsys.readouterr().out
    assert ("PASS models shown: {'whole': 1}" in out) == (result == 0)
    assert PLACE not in out
