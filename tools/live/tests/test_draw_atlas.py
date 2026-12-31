import asyncio
import base64
import io
import json
import traceback
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import aiohttp
import numpy as np
import pytest
from aiohttp import web
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]
from PIL import Image
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from draw import atlas
from draw.atlas import Atlas, AtlasError, decode_depth, encode_depth
from draw.contract import TARGET, Adapter, Camera, ContextPhoto, DrawBundle, DrawError

SCHEMA = json.loads((Path(__file__).parent / "fixtures/atlas.json").read_text())
API = "api.atlas.worldlabs.ai"
STORE = "https://files.invalid"
JOB = uuid4()
CAPTURED = 1730000000123
SECRET = uuid4().hex
TARGET_CAMERA = Camera.from_pose7(
    [2, 3, 4, 0, 0, 0, 1], width=1280, height=720, fx=800, fy=760, cx=639, cy=365
)


def adapter(seconds=30) -> Atlas:
    return Atlas(JOB, datetime.now(UTC) + timedelta(seconds=seconds))


def scene() -> DrawBundle:
    pose = np.eye(4)
    pose[:3, :3] = Rotation.from_euler("xyz", [2.9, -0.4, 0.3]).as_matrix()
    pose[:3, 3] = [-2, 0.5, 4]
    camera = Camera(*TARGET, 1100, 1100, 620, 390, pose)
    y, x = np.indices((720, 1280))
    z = (2 / (1 + (x + 0.5 - 620) / 1600 + (y + 0.5 - 390) / 2100)).astype(np.float32)
    z[0, 0] = 0
    rgb = np.stack([x, y, x + y], -1).astype(np.uint8)
    photo = ContextPhoto(rgb, camera, z, "live", "private-source", CAPTURED, 10, "sensor", 1.1, 0.9)
    return DrawBundle(TARGET_CAMERA, [photo], CAPTURED - 10, simulated=True)


class Server:
    def __init__(self) -> None:
        self.transient = True
        self.inputs: dict[str, bytes] = {}
        self.sizes: dict[str, int] = {}
        self.created: list[str] = []
        self.deleted: list[str] = []
        self.checked: list[str] = []
        self.retained = ""
        self.requests = 0
        self.submits: list[tuple[str, bytes]] = []
        self.statuses: list[int] = []
        self.upload_status = 200
        self.download_status = 200
        self.delete_status = 204
        self.mutations: list[tuple[str, float]] = []
        self.now = 0.0
        self.refuse_once: set[str] = set()
        self.inline_count = 0
        self.hold_asset = ""
        self.first_ready = False
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.bad_asset = ""
        self.first_id = "asset_0"
        self.polls = 0
        self.cancelled = False
        self.pending = False
        self.refusal = ""
        self.error: dict | None = None
        self.output = io.BytesIO()
        Image.new("RGB", TARGET).save(self.output, "JPEG")
        self.failures: list[Exception] = []

    async def handle(self, req: web.BaseRequest) -> web.Response:
        try:
            return await self.route(req)
        except (AssertionError, ValidationError, LookupError, ValueError, TypeError) as exc:
            self.failures.append(exc)
            return web.Response(status=500)

    def terminal(self):
        if self.error:
            return {"id": "op_1", "done": True, "error": self.error}
        asset = {"assetId": "asset_result", "url": STORE + "/result?sig=a%2Fb"}
        target = json.loads(self.submits[0][1])["targetCameras"][0]
        return {
            "id": "op_1",
            "done": True,
            "response": {"frames": [{"imageAsset": asset, "camera": target}]},
        }

    async def route(self, req):
        raw = await req.read()
        assert str(JOB) not in str(req.headers) + req.raw_path
        assert SECRET.encode() not in raw and SECRET not in req.raw_path
        assert "private-source" not in req.raw_path and b"private-source" not in raw
        assert str(CAPTURED).encode() not in raw
        if req.host == "files.invalid":
            assert "WLT-Api-Key" not in req.headers and SECRET not in str(req.headers)
            assert "Idempotency-Key" not in req.headers and "Cookie" not in req.headers
            assert req.raw_path.endswith("?sig=a%2Fb")
            if req.method == "PUT":
                key = req.path[1:]
                assert req.headers["X-Part"] == key and req.content_type == "image/png"
                assert len(raw) == self.sizes[key]
                with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
                    assert not image.info
                    image.load()
                if "put" in self.refuse_once:
                    return self.rate_limit("put")
                self.inputs[key] = raw
                return web.Response(status=self.upload_status)
            assert req.method == "GET" and req.path == "/result" and not raw
            assert not self.deleted
            if self.download_status != 200:
                return web.json_response(
                    {"code": "CONTENT_POLICY", "detail": SECRET}, status=self.download_status
                )
            return web.Response(body=self.output.getvalue())

        assert req.host == API and req.headers["WLT-Api-Key"] == SECRET
        assert req.path.startswith("/api/v2/")
        path = req.path.removeprefix("/api/v2/")
        if req.method == "DELETE":
            assert not raw and path.startswith("assets/")
            if "delete" in self.refuse_once and path == "assets/asset_0":
                return self.rate_limit("delete")
            self.deleted.append(path.split("/")[1])
            return web.Response(status=self.delete_status)
        if req.method == "GET":
            if path.startswith("assets/"):
                key = path.split("/")[1]
                assert not raw and key in self.deleted
                self.checked.append(key)
                if key == self.retained or self.delete_status != 204:
                    return web.json_response({"id": key})
                return web.Response(status=404)
            assert not raw and path == "operations/op_1"
            self.polls += 1
            return web.json_response(self.terminal())
        assert req.method == "POST"
        body = json.loads(raw)
        name = {
            "assets": "Create",
            "createUploadUrl": "CreateUploadUrl",
            "completeUpload": "CompleteUpload",
            "cancel": "Cancel",
            "atlasGenerate": "AtlasGenerateRequest",
        }[path.split(":")[-1]]
        Draft202012Validator({**SCHEMA, "$ref": "#/$defs/" + name}).validate(body)
        if name in self.refuse_once:
            return self.rate_limit(name)
        if path == "assets":
            assert body["asset"]["displayName"] in ("image.png", "depth.png")
            key = f"asset_{len(self.created)}" if self.created else self.first_id
            state = "CREATED"
            if "base64" in body["asset"]:
                assert self.first_ready
                if "inline" in self.refuse_once:
                    return self.rate_limit("inline")
                data = base64.b64decode(body["asset"]["base64"], validate=True)
                assert len(data) < 10 * 1024**2
                with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
                    assert not image.info
                    image.load()
                self.inputs[key] = data
                self.inline_count += 1
                state = "READY"
            self.created.append(key)
            if key == self.hold_asset:
                self.started.set()
                await self.release.wait()
            transient = not self.transient if key == self.bad_asset else self.transient
            return web.json_response({"id": key, "state": state, "transient": transient})
        if path.startswith("assets/"):
            key, action = path.split("/")[1].split(":")
            assert key in self.created
            if action == "createUploadUrl":
                self.sizes[key] = body["contentLength"]
                return web.json_response(
                    {
                        "method": "PUT",
                        "headers": {"Content-Type": "image/png", "X-Part": key},
                        "uploadUrl": STORE + "/" + key + "?sig=a%2Fb",
                    }
                )
            assert action == "completeUpload" and key in self.inputs
            if key == self.first_id:
                self.first_ready = True
            return web.json_response({"id": key, "state": "READY", "transient": self.transient})
        if path == "operations/op_1:cancel":
            self.cancelled = True
            assert body["requestId"] == self.submits[0][0]
            return web.json_response({})
        assert req.path_qs == "/api/v2/tasks:atlasGenerate?wait=true"
        if self.transient:
            assert body.pop("purgeContentOnOperationCompletion") is True
        assert body["returnDepth"] is body["enhancePrompt"] is False
        assert set(body) == {
            "contextFrames",
            "targetCameras",
            "prompt",
            "returnDepth",
            "enhancePrompt",
        }
        key = req.headers["Idempotency-Key"]
        assert 0 < len(key) <= 128 and str(JOB) not in key
        self.submits.append((key, raw))
        if self.statuses:
            status = self.statuses.pop(0)
            return web.json_response(
                {"detail": SECRET, "code": self.refusal},
                status=status,
                headers={"Retry-After": "7", "Location": STORE},
            )
        op = {"id": "op_1", "done": False} if self.pending else self.terminal()
        return web.json_response(op, status=201)

    def rate_limit(self, action):
        self.refuse_once.remove(action)
        return web.json_response(
            {"code": "RATE_LIMIT_EXCEEDED"}, status=429, headers={"Retry-After": "2"}
        )


@pytest.fixture
async def server(monkeypatch):
    monkeypatch.delenv("ATLAS_REAL_PHOTOS", raising=False)
    monkeypatch.setenv("WORLDLABS_API_KEY", SECRET)
    monkeypatch.setenv("ATLAS_USD_PER_PICTURE", "0.012")
    fake = Server()
    request = aiohttp.ClientSession.request

    def observe(session, method, url, **kwargs):
        fake.requests += 1
        if method != "GET":
            fake.mutations.append((method + " " + str(url).split("/")[-1], fake.now))
        return request(session, method, url, **kwargs)

    async def advance(seconds):
        fake.now += seconds
        await asyncio.sleep(0)

    monkeypatch.setattr(aiohttp.ClientSession, "request", observe)
    monkeypatch.setattr(atlas, "monotonic", lambda: fake.now)
    monkeypatch.setattr(atlas, "sleep", advance)
    # Exercise aiohttp's HTTP parser and serializer without opening a socket.
    loop = asyncio.get_running_loop()
    server = web.Server(fake.handle, access_log=None, tcp_keepalive=False)

    class Pipe(asyncio.Transport):
        closed = False

        def __init__(self, peer):
            super().__init__()
            self.peer = peer

        def write(self, data):
            loop.call_soon(self.peer.data_received, bytes(data))

        def is_closing(self):
            return self.closed

        def close(self):
            if not self.closed:
                self.closed = True
                loop.call_soon(self.peer.connection_lost, None)

    async def connect(connector, req, traces, timeout):
        assert req.url.scheme == "https"
        client, peer = connector._factory(), server()
        client.connection_made(Pipe(peer))
        peer.connection_made(Pipe(client))
        return client

    # The sandbox also denies writes to asyncio's thread wakeup socket.
    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(asyncio, "to_thread", inline)
    monkeypatch.setattr(aiohttp.TCPConnector, "_create_connection", connect)
    yield fake
    server.pre_shutdown()
    await server.shutdown(1)
    if fake.failures:
        raise fake.failures[0]


async def test_wire_geometry_and_picture(server, caplog, monkeypatch) -> None:
    server.pending = True
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    bundle = scene()
    model: Adapter = adapter()
    assert model.max_photos == 16 and model.name == "atlas"
    pic = await model.draw(bundle)
    assert pic.data == server.output.getvalue() and pic.model_version == "atlasGenerate"
    assert pic.cost_usd == model.estimate_usd(bundle) == 0.012
    assert server.polls == 1 and len(server.submits) == 1
    assert sorted(server.deleted) == [*server.created, "asset_result"]
    assert SECRET not in repr(model) + repr(pic) + caplog.text
    body = json.loads(server.submits[0][1])
    (target,) = body["targetCameras"]
    assert target["intrinsics"] == {
        "width": 1280,
        "height": 720,
        "fx": 800,
        "fy": 760,
        "cx": 639,
        "cy": 365,
    }
    assert target["extrinsics"] == {
        "position": [2, 3, 4],
        "quaternion": [0, 0, 0, 1],
        "coordinateSystem": "rub",
    }
    (frame,) = body["contextFrames"]
    photo = bundle.photos[0]
    rgb = server.inputs[frame["imageAsset"]["assetId"]]
    np.testing.assert_array_equal(np.asarray(Image.open(io.BytesIO(rgb))), photo.rgb)

    # Decode only the wire fields using the Atlas log formula and RUB pinhole rays.
    depth = frame["depth"]
    data = server.inputs[depth["logDepthAsset"]["assetId"]]
    p = np.asarray(Image.open(io.BytesIO(data)))
    assert p.dtype == np.uint16 and p.shape == photo.depth.shape
    assert np.array_equal(p == 0, photo.depth == 0)
    assert p.flat[photo.depth.argmax()] == 1
    near, far = depth["zMin"], depth["zMax"]
    assert (near, far) == (photo.depth[p > 0].min(), photo.depth.max())
    z = near * (far / near) ** (1 - p[p > 0] / 65535)
    np.testing.assert_array_equal(decode_depth(data, near, far)[p > 0], z.astype(np.float32))
    k = frame["camera"]["intrinsics"]
    pose = frame["camera"]["extrinsics"]
    assert (k["width"], k["height"]) == photo.camera.size
    assert pose["coordinateSystem"] == "rub"
    y, x = np.where(p > 0)
    u, v = x + 0.5, y + 0.5
    rays = np.column_stack(((u - k["cx"]) / k["fx"], -(v - k["cy"]) / k["fy"], -np.ones_like(u)))
    world = Rotation.from_quat(pose["quaternion"]).apply(rays * z[:, None]) + pose["position"]
    truth = photo.camera.unproject(np.column_stack((u, v, photo.depth[p > 0])))
    error = np.linalg.norm(world - truth, axis=1)
    print(f"Maximum Atlas world error: {error.max() * 1000:.6f} mm")
    # Farthest pixel uses one full log step to avoid zero. Others round within half a step.
    assert (
        error.max()
        <= far * np.expm1(np.log(far / near) / 65535) * np.linalg.norm(rays, axis=1).max()
    )
    with pytest.raises(DrawError, match="rejected"):
        await model.draw(bundle)
    assert len(server.submits) == 1


async def test_context_order(server):
    bundle = scene()
    photo = bundle.photos[0]
    scan = replace(photo, source="scan", sensor_id="other", depth=photo.depth * 2)
    await adapter().draw(replace(bundle, photos=[scan, photo]))
    first, second = json.loads(server.submits[0][1])["contextFrames"]
    assert first["depth"]["zMax"] == 2 * second["depth"]["zMax"]
    assert sorted(server.deleted) == [*server.created, "asset_result"]


@pytest.mark.parametrize("value", [0, 2.5])
def test_constant_depth(value):
    z = np.full((2, 3), value, np.float32)
    z[0, 0] = 0
    data, near, far = encode_depth(z)
    assert 0 < near == far
    np.testing.assert_array_equal(decode_depth(data, near, far), z)


@pytest.mark.parametrize("price", [None, "", "0", "-2", "nan", "inf", "x"])
async def test_no_price(server, monkeypatch, price):
    if price is None:
        monkeypatch.delenv("ATLAS_USD_PER_PICTURE")
    else:
        monkeypatch.setenv("ATLAS_USD_PER_PICTURE", price)
    model = adapter()
    assert not model.available
    with pytest.raises(DrawError, match="unavailable") as exc:
        await model.draw(scene())
    assert not exc.value.billed and not server.created


async def test_no_key(server, monkeypatch):
    monkeypatch.delenv("WORLDLABS_API_KEY")
    assert not adapter().available
    with pytest.raises(DrawError, match="unavailable"):
        adapter().estimate_usd(scene())


async def test_size_and_limit_before_upload(server):
    bundle = scene()
    photos = list(bundle.photos)
    bundle = replace(bundle, photos=photos)
    photos.append(replace(photos[0], rgb=photos[0].rgb[1:]))
    with pytest.raises(DrawError, match="invalid_bundle") as exc:
        await adapter().draw(bundle)
    assert not exc.value.billed
    with pytest.raises(DrawError, match="over_limit"):
        await adapter().draw(replace(bundle, photos=[photos[0]] * 17))
    assert not server.created


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "rejected"),
        (401, "unavailable"),
        (402, "unavailable"),
        (403, "unavailable"),
        (404, "unavailable"),
        (409, "rejected"),
        (412, "unavailable"),
        (422, "rejected"),
        (451, "unavailable"),
        (307, "provider_error"),
    ],
)
async def test_no_replay_or_redirect(server, status, code, caplog):
    server.statuses = [status]
    with pytest.raises(AtlasError, match=code) as exc:
        await adapter().draw(scene())
    assert exc.value.billing is (None if status in (307, 409) else False)
    if status == 412:
        assert exc.value.reason == "purge_precondition_failed"
    assert len(server.submits) == 1 and sorted(server.deleted) == server.created
    assert SECRET not in repr(exc.value) + caplog.text + "".join(
        traceback.format_exception(exc.value)
    )


@pytest.mark.parametrize("setting", [None, "ON", "true", "1", "on "])
async def test_real_refused_before_network(server, monkeypatch, setting):
    if setting is not None:
        monkeypatch.setenv("ATLAS_REAL_PHOTOS", setting)
    with pytest.raises(AtlasError, match="unavailable") as exc:
        await adapter().draw(replace(scene(), simulated=False))
    assert exc.value.billing is False and server.requests == 0


@pytest.mark.parametrize("transient", [True, False])
async def test_simulated_account_purge_and_cleanup(server, transient):
    server.transient = transient
    model = adapter()
    await model.draw(scene())
    body = json.loads(server.submits[0][1])
    assert ("purgeContentOnOperationCompletion" in body) is transient
    assert sorted(server.checked) == sorted(server.deleted) == [*server.created, "asset_result"]
    assert model.leftover == 0


@pytest.mark.parametrize("transient", [True, False])
async def test_real_uses_account_purge_and_same_uploads(server, monkeypatch, transient):
    monkeypatch.setenv("ATLAS_REAL_PHOTOS", "on")
    server.transient = transient
    await adapter().draw(replace(scene(), simulated=False))
    assert server.inline_count == 1 and len(server.sizes) == 1
    assert ("purgeContentOnOperationCompletion" in json.loads(server.submits[0][1])) is transient
    assert sorted(server.checked) == sorted(server.deleted) == [*server.created, "asset_result"]


@pytest.mark.parametrize("simulated", [True, False])
@pytest.mark.parametrize("transient", [True, False])
async def test_mixed_uploads_never_submitted(server, monkeypatch, simulated, transient):
    monkeypatch.setenv("ATLAS_REAL_PHOTOS", "on")
    server.transient = transient
    server.bad_asset = "asset_1"
    with pytest.raises(AtlasError, match="unavailable") as exc:
        await adapter().draw(replace(scene(), simulated=simulated))
    assert not exc.value.billed and not server.submits
    assert sorted(server.checked) == server.created


async def test_partial_upload_failure(server, caplog):
    server.upload_status = 503
    server.delete_status = 500
    model = adapter()
    with pytest.raises(AtlasError) as exc:
        await model.draw(scene())
    assert not exc.value.billed and not server.submits
    assert server.created == ["asset_0"] and server.deleted == ["asset_0"] * 3
    server.delete_status = 204
    await model.retry_cleanup()
    assert not model.leftover and server.checked == server.created * 2
    assert "deletion unconfirmed" not in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize("failure", ["delete", "verify"])
async def test_leftovers_do_not_lose_picture(server, caplog, failure, monkeypatch):
    if failure == "delete":
        server.delete_status = 500
    else:
        server.retained = "asset_result"
    model = adapter()
    pic = await model.draw(scene())
    assert pic.data == server.output.getvalue()
    assert sorted(server.checked) == [*server.created, "asset_result"]
    assert model.leftover == (3 if failure == "delete" else 1)
    # End the retry window without a real minute of waiting.
    monkeypatch.setattr(atlas, "_backoff", AsyncMock(side_effect=TimeoutError))
    await model.retry_cleanup()
    assert caplog.records[-1].levelname == "ERROR"
    assert caplog.messages[-1] == f"Atlas asset deletion unconfirmed: {model.leftover}"
    assert not any(key in caplog.text for key in [SECRET, *server.checked])


async def test_shutdown_during_retries_logs_count_only(server, caplog, monkeypatch):
    server.retained = "asset_result"
    model = adapter()
    await model.draw(scene())
    started = asyncio.Event()

    async def wait(attempt):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(atlas, "_backoff", wait)
    retry = asyncio.create_task(model.retry_cleanup())
    await started.wait()
    retry.cancel()
    with pytest.raises(asyncio.CancelledError):
        await retry
    assert caplog.records[-1].levelname == "ERROR"
    assert caplog.messages[-1] == "Atlas asset deletion unconfirmed: 1"
    assert SECRET not in caplog.text and "asset_result" not in caplog.text


async def test_retry_only_unconfirmed_output(server, caplog):
    server.retained = "asset_result"
    model = adapter()
    await model.draw(scene())
    server.retained = None
    await model.retry_cleanup()
    assert not model.leftover and "deletion unconfirmed" not in caplog.text
    assert server.deleted[-1] == server.checked[-1] == "asset_result"
    assert len(server.checked) == len(server.deleted) == 4


async def test_get_refusal_is_unconfirmed(server, monkeypatch, caplog):
    route = server.route

    async def unavailable(req):
        if req.method == "GET" and req.path.endswith("/assets/asset_result"):
            return web.json_response({"detail": SECRET}, status=403)
        return await route(req)

    monkeypatch.setattr(server, "route", unavailable)
    model = adapter()
    await model.draw(scene())
    assert model.leftover == 1 and len(server.checked) == 2
    assert SECRET not in caplog.text and "asset_result" not in caplog.text


async def test_cli_replays_privately_as_png(server, tmp_path, capsys, monkeypatch):
    output = tmp_path / "out.png"
    monkeypatch.setattr("sys.argv", ["draw.atlas", str(tmp_path), str(output)])
    replace(scene(), simulated=False).save(tmp_path)
    with pytest.raises(SystemExit, match="unavailable"):
        await atlas.main()
    assert server.requests == 0 and not output.exists()
    scene().save(tmp_path)
    server.transient = False
    await atlas.main()
    assert output.read_bytes().startswith(b"\x89PNG")
    out, err = capsys.readouterr()
    assert "s $" in out and "0.012" in out and "leftover=0" in out
    assert SECRET not in out + err


@pytest.mark.parametrize("status", [429, 500, 503, 504])
async def test_same_key_same_bytes_and_retry_after(server, status):
    server.statuses = [status]
    await adapter().draw(scene())
    attempts = [t for path, t in server.mutations if "atlasGenerate" in path]
    assert attempts[1] - attempts[0] >= 7
    assert len(server.submits) == 2 and server.submits[0] == server.submits[1]
    assert server.polls == 0 and sorted(server.deleted) == [*server.created, "asset_result"]


async def test_retry_budget_and_ambiguous_billing(server, monkeypatch):
    server.statuses = [504, 503, 429]
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    with pytest.raises(AtlasError) as exc:
        await adapter().draw(scene())
    assert len(server.submits) == 3 and len(set(server.submits)) == 1
    assert exc.value.billing is None and exc.value.billed
    assert sorted(server.deleted) == server.created


@pytest.mark.parametrize("reason", ["RATE_LIMIT_EXCEEDED", "CONCURRENCY_CONFLICT"])
async def test_rate_limit_billing(server, monkeypatch, reason):
    server.statuses = [429] * 3
    server.refusal = reason
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    with pytest.raises(AtlasError, match="unavailable") as exc:
        await adapter().draw(scene())
    assert exc.value.billing is (None if reason == "CONCURRENCY_CONFLICT" else False)


async def test_lost_reply_does_not_expose_http_exception(server, monkeypatch, caplog):
    real = aiohttp.ClientSession.request

    def broken(session, method, url, **kwargs):
        if "atlasGenerate" in str(url):
            raise aiohttp.ServerDisconnectedError(SECRET)
        return real(session, method, url, **kwargs)

    monkeypatch.setattr(aiohttp.ClientSession, "request", broken)
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    with pytest.raises(AtlasError, match="provider_error") as exc:
        await adapter().draw(scene())
    assert exc.value.billing is None and exc.value.__context__ is None
    assert SECRET not in caplog.text + "".join(traceback.format_exception(exc.value))
    assert sorted(server.deleted) == server.created


@pytest.mark.parametrize(
    ("reason", "number", "code", "billing"),
    [
        ("CONTENT_POLICY", 3, "rejected", None),
        ("INVALID_INPUT", 3, "rejected", False),
        ("THROTTLED", 8, "unavailable", False),
        ("EXECUTION_FAILED", 13, "provider_error", None),
        ("EXECUTION_TIMEOUT", 4, "timeout", None),
    ],
)
async def test_terminal_failure(server, reason, number, code, billing, caplog):
    server.error = {
        "code": number,
        "message": SECRET,
        "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}],
    }
    with pytest.raises(AtlasError, match=code) as exc:
        await adapter().draw(scene())
    assert exc.value.billing is billing and exc.value.reason == reason.lower()
    assert len(server.submits) == 1 and not server.cancelled
    assert sorted(server.deleted) == server.created and SECRET not in str(exc.value) + caplog.text


@pytest.mark.parametrize("blocked", [True, False])
async def test_failed_output_is_billed_and_deleted(server, blocked):
    if blocked:
        server.download_status = 403
    else:
        server.output = io.BytesIO(b"broken")
    with pytest.raises(AtlasError) as exc:
        await adapter().draw(scene())
    assert exc.value.code == ("rejected" if blocked else "invalid_output")
    assert exc.value.billing is True and exc.value.billed
    assert sorted(server.deleted) == [*server.created, "asset_result"]


@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupt_cancels_then_deletes_racing_output(server, monkeypatch, cancel):
    server.pending = True
    polling = asyncio.Event()

    async def blocked(attempt):
        polling.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(atlas, "_backoff", blocked)
    # Expire the real draw timer only after submission. On a loaded host
    # encoding and uploads alone can outlast a fixed 250 ms deadline.
    model = adapter(10)
    timers = []
    original = asyncio.timeout

    def timeout(seconds):
        timer = original(seconds)
        if asyncio.current_task() is task:
            timers.append(timer)
        return timer

    task = asyncio.create_task(model.draw(scene()))
    monkeypatch.setattr(asyncio, "timeout", timeout)
    async with asyncio.timeout(2):
        await polling.wait()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            model._deadline = datetime.now(UTC)
            timers[0].reschedule(asyncio.get_running_loop().time())
            with pytest.raises(AtlasError, match="timeout") as exc:
                await task
            assert exc.value.billing is None and exc.value.billed
    assert server.cancelled and server.polls == 1 and len(server.submits) == 1
    assert sorted(server.deleted) == [*server.created, "asset_result"]
    assert sorted(server.checked) == sorted(server.deleted)


async def test_deadline_before_work(server):
    with pytest.raises(DrawError, match="timeout") as exc:
        await adapter(-1).draw(scene())
    assert not exc.value.billed and not server.created


async def test_full_context_pacing_and_order(server):
    bundle = scene()
    photo = bundle.photos[0]
    photos = [
        replace(
            photo,
            source="scan" if i % 2 else "live",
            rgb=photo.rgb + i,
            depth=photo.depth * (i + 1),
        )
        for i in range(16)
    ]
    await adapter().draw(replace(bundle, photos=photos))
    assert server.inline_count == 31 and list(server.sizes) == ["asset_0"]
    # 34 asset API calls, one signed PUT, one submission, 33 deletes.
    assert len(server.mutations) == 69
    times = [t for _, t in server.mutations]
    assert all(b - a > 0.1 for a, b in pairwise(times))
    frames = json.loads(server.submits[0][1])["contextFrames"]
    for frame, photo in zip(frames, photos[1::2] + photos[::2], strict=True):
        rgb = server.inputs[frame["imageAsset"]["assetId"]]
        np.testing.assert_array_equal(np.asarray(Image.open(io.BytesIO(rgb))), photo.rgb)
        assert frame["depth"]["zMax"] == float(photo.depth.max())
    assert sorted(server.deleted) == sorted([*server.created, "asset_result"])


@pytest.mark.parametrize(
    ("action", "mutation"),
    [
        ("Create", "POST assets"),
        ("CreateUploadUrl", "POST asset_0:createUploadUrl"),
        ("put", "PUT asset_0?sig=a%2Fb"),
        ("CompleteUpload", "POST asset_0:completeUpload"),
        ("inline", "POST assets"),
        ("delete", "DELETE asset_0"),
    ],
)
async def test_refused_mutations_retry_after(server, action, mutation):
    server.refuse_once.add(action)
    await adapter().draw(scene())
    assert not server.refuse_once
    assert len(server.created) == 2
    assert sorted(server.deleted) == [*server.created, "asset_result"]
    attempts = [t for path, t in server.mutations if path == mutation]
    if action == "inline":
        attempts = attempts[1:]
    assert attempts[1] - attempts[0] >= 2


@pytest.mark.parametrize(
    ("status", "code", "count"),
    [
        (429, "RATE_LIMIT_EXCEEDED", 3),
        (429, "CONCURRENCY_CONFLICT", 1),
        (503, "", 1),
    ],
)
async def test_inline_retry_budget(server, monkeypatch, status, code, count):
    route = server.route

    async def fail_inline(req):
        if req.path == "/api/v2/assets" and server.first_ready:
            Draft202012Validator({**SCHEMA, "$ref": "#/$defs/Create"}).validate(await req.json())
            return web.json_response({"code": code}, status=status)
        return await route(req)

    monkeypatch.setattr(server, "route", fail_inline)
    with pytest.raises(AtlasError, match="unavailable"):
        await adapter().draw(scene())
    assert sum(path == "POST assets" for path, _ in server.mutations) == 1 + count
    assert not server.submits and server.deleted == server.created


@pytest.mark.parametrize("cancel", [True, False])
async def test_parallel_upload_drains_before_cleanup(server, cancel):
    bundle = scene()
    server.hold_asset = "asset_1"
    if not cancel:
        server.bad_asset = "asset_2"
    task = asyncio.create_task(adapter().draw(replace(bundle, photos=list(bundle.photos) * 8)))
    try:
        async with asyncio.timeout(2):
            await server.started.wait()
            while "asset_2" not in server.created:
                await asyncio.sleep(0)
            if cancel:
                task.cancel()
            assert not server.deleted
    finally:
        server.release.set()
        with pytest.raises(asyncio.CancelledError if cancel else AtlasError):
            await task
    assert not server.submits
    assert sorted(server.deleted) == sorted(server.created)


async def test_first_id_recorded_before_validation(server):
    server.first_id = "asset.unexpected"
    with pytest.raises(AtlasError):
        await adapter().draw(scene())
    assert server.deleted == [server.first_id] and not server.inputs


async def test_inline_limit_is_exclusive(server, monkeypatch):
    depth, _, _ = encode_depth(scene().photos[0].depth)
    monkeypatch.setattr(atlas, "_INLINE_LIMIT", len(depth))
    await adapter().draw(scene())
    assert list(server.sizes) == ["asset_0", "asset_1"] and not server.inline_count


async def test_cancel_during_first_create(server):
    server.hold_asset = server.first_id
    task = asyncio.create_task(adapter().draw(scene()))
    async with asyncio.timeout(2):
        await server.started.wait()
        task.cancel()
        server.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert server.deleted == [server.first_id] and not server.inputs


async def test_delete_retries_within_cleanup_budget_after_job_deadline(server, monkeypatch, caplog):
    server.refuse_once.add("delete")
    model = adapter()

    async def expire(attempt, retry_after):
        assert retry_after == "2"
        model._deadline = datetime.now(UTC) - timedelta(seconds=1)

    monkeypatch.setattr(atlas, "_backoff", expire)
    await model.draw(scene())
    assert sum(path == "DELETE asset_0" for path, _ in server.mutations) == 2
    assert sorted(server.deleted) == [*server.created, "asset_result"]
    assert "deletion unconfirmed" not in caplog.text


async def test_transient_download_and_input_and_output_deletes(server, monkeypatch):
    route = server.route
    retried = set()

    async def transient(req):
        download = req.host == "files.invalid" and req.method == "GET"
        if (download or req.method == "DELETE") and req.raw_path not in retried:
            retried.add(req.raw_path)
            return web.Response(status=503)
        return await route(req)

    monkeypatch.setattr(server, "route", transient)
    picture = await adapter().draw(scene())
    assert len(server.submits) == 1 and picture.data == server.output.getvalue()
    assert len(retried) == 4 and sorted(server.deleted) == [*server.created, "asset_result"]


async def test_stop_during_submission_cancels_returned_operation(server, monkeypatch):
    server.pending = True
    route = server.route

    async def pause(req):
        reply = await route(req)
        if "atlasGenerate" in req.path:
            server.started.set()
            await server.release.wait()
        return reply

    monkeypatch.setattr(server, "route", pause)
    task = asyncio.create_task(adapter().draw(scene()))
    async with asyncio.timeout(2):
        await server.started.wait()
        task.cancel()
        server.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert server.cancelled and sorted(server.deleted) == [*server.created, "asset_result"]


async def test_stalled_delete_leaves_time_for_retry(server, monkeypatch):
    route = server.route
    stalled = False

    async def stall(req):
        nonlocal stalled
        if req.method == "DELETE" and not stalled:
            stalled = True
            await server.release.wait()
            return web.Response(status=503)
        return await route(req)

    monkeypatch.setattr(server, "route", stall)
    try:
        await adapter().draw(scene())
        assert sorted(server.deleted) == [*server.created, "asset_result"]
    finally:
        server.release.set()


@pytest.mark.parametrize("n", [0, 1, 2])
@pytest.mark.parametrize("scans", [True, False])
def test_prompt(n, scans):
    text = atlas.prompt(n, scans)
    if not n:
        assert text == "A photographic scene with natural colors and realistic textures."
        return
    phrase = "1 reference photograph shows" if n == 1 else "2 reference photographs show"
    assert f"The last {phrase} this moment: every person" in text
    assert "room" not in text
    assert ("The earlier reference photographs" in text) == scans
    assert text.endswith(
        "Natural light, sharp focus, real materials, small everyday imperfections."
    )
