import asyncio
import base64
import io
import json
import traceback
from dataclasses import replace
from datetime import UTC, datetime, timedelta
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
from draw.contract import TARGET, Camera, ContextPhoto, DrawBundle, DrawError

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
    def __init__(self):
        self.requests = 0
        self.mutations = []
        self.now = 0.0
        self.failures = []
        self.submits = []
        self.created = []
        self.deleted = []
        self.checked = []
        self.statuses = []
        self.error = None
        self.signed = False
        self.stuck = False
        self.missing_output = False
        self.refused = False
        self.pending = False
        self.cancelled = False
        self.polls = 0
        self.trace_error = False
        self.delete_failures = 0
        self.retained = ""
        self.traces = {}
        self.pages = {}
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.output = io.BytesIO()
        Image.new("RGB", TARGET).save(self.output, "JPEG")

    async def handle(self, req):
        try:
            return await self.route(req)
        except (AssertionError, ValidationError, LookupError, ValueError, TypeError) as exc:
            self.failures.append(exc)
            return web.Response(status=500)

    def terminal(self):
        if self.error:
            return {"id": "op_1", "done": True, "error": self.error}
        return {
            "id": "op_1",
            "done": True,
            "response": {
                "frames": [
                    {
                        "imageAsset": {
                            "assetId": "asset_result",
                            "url": STORE + "/out?sig=private",
                        },
                        "depth": {"logDepthAsset": {"assetId": "out_depth"}},
                    }
                ]
            },
        }

    async def route(self, req):
        req._client_max_size = 4_000_000
        raw = await req.read()
        assert SECRET.encode() not in raw and SECRET not in req.raw_path
        assert b"private-source" not in raw and str(JOB) not in str(req.headers)
        if req.host == "files.invalid":
            assert "WLT-Api-Key" not in req.headers and req.method == "GET"
            return web.json_response({"message": SECRET}, status=403)
        assert req.host == API and req.headers["WLT-Api-Key"] == SECRET
        path = req.path.removeprefix("/api/v2/")
        if path == "operations":
            return web.json_response(self.pages[req.query.get("pageToken", "")])
        if path.endswith(":trace"):
            if self.trace_error:
                return web.json_response({"message": SECRET}, status=403)
            return web.json_response({"request": self.traces[path.split("/")[1].split(":")[0]]})
        if path == "operations/op_1:cancel":
            assert json.loads(raw)["requestId"] == self.submits[0][0]
            self.cancelled = True
            return web.json_response({"done": False})
        if path == "operations/op_1":
            self.polls += 1
            if self.missing_output:
                return web.Response(status=503)
            if self.pending and (not self.cancelled or self.stuck):
                return web.json_response({"id": "op_1", "done": False})
            self.pending = False
            return web.json_response(self.terminal())
        if path.startswith("assets/"):
            assert not self.pending
            key = path.split("/")[1]
            if req.method == "DELETE":
                self.deleted.append(key)
                if self.delete_failures:
                    self.delete_failures -= 1
                    return web.json_response({"message": SECRET}, status=500)
                return web.Response(status=204)
            assert req.method == "GET" and key in self.deleted
            self.checked.append(key)
            return web.Response(status=200 if key == self.retained else 404)
        assert req.path_qs == "/api/v2/tasks:atlasGenerate?wait=true" and req.method == "POST"
        self.submits.append((req.headers["Idempotency-Key"], raw))
        body = json.loads(raw)
        Draft202012Validator(SCHEMA).validate(body)
        assert body["purgeContentOnOperationCompletion"] is body["base64Outputs"] is True
        assert body["returnDepth"] is body["enhancePrompt"] is False
        if self.statuses:
            if self.refused:
                self.started.set()
                await self.release.wait()
            return web.json_response(
                {"code": "RATE_LIMIT_EXCEEDED", "message": SECRET},
                status=self.statuses.pop(0),
                headers={"Retry-After": "7"},
            )

        def asset():
            key = f"asset_{len(self.created)}"
            self.created.append(key)
            return {"assetId": key}

        for f in body["contextFrames"]:
            assert f["imageAsset"]["base64"] and f["depth"]["logDepthAsset"]["base64"]
            f["imageAsset"] = asset()
            f["depth"]["logDepthAsset"] = asset()
            f["depth"]["confidenceAsset"] = asset()
            f["maskAsset"] = asset()
        self.traces["op_1"] = body
        self.started.set()
        if self.pending:
            return web.json_response({"id": "op_1", "done": False})
        op = self.terminal()
        if not self.error and not self.signed:
            op["response"]["frames"][0]["imageAsset"] = {
                "base64": "data:image/jpeg;base64,"
                + base64.b64encode(self.output.getvalue()).decode()
            }
        return web.json_response(op)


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
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    bundle = scene()
    model = adapter()
    assert model.max_photos == 16 and model.name == "atlas"
    pic = await model.draw(bundle)
    assert pic.data == server.output.getvalue() and pic.model_version == "atlasGenerate"
    assert pic.cost_usd == model.estimate_usd(bundle) == 0.012
    assert len(server.submits) == 1 and not server.deleted
    await model.retry_cleanup()
    assert set(server.checked) == {*server.created, "asset_result", "out_depth"}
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
    rgb = base64.b64decode(frame["imageAsset"]["base64"])
    assert Image.open(io.BytesIO(rgb)).format == "JPEG"

    # Decode only the wire fields using the Atlas log formula and RUB pinhole rays.
    depth = frame["depth"]
    data = base64.b64decode(depth["logDepthAsset"]["base64"])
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
    from draw.worker import sent_photos

    scan = replace(photo, source="scan", sensor_id="other", depth=photo.depth * 2, scan_revision=32)
    model = adapter()
    bundle = replace(bundle, photos=[photo, scan])
    assert sent_photos(model, bundle) == [
        {"source": "scan", "sensorId": "other", "revision": 32},
        {"source": "live", "sensorId": photo.sensor_id, "offsetMs": 10},
    ]
    await model.draw(bundle)
    await model.retry_cleanup()
    first, second = json.loads(server.submits[0][1])["contextFrames"]
    assert first["depth"]["zMax"] == 2 * second["depth"]["zMax"]
    assert set(server.checked) == {*server.created, "asset_result", "out_depth"}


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


async def test_cli_replays_privately_as_png(server, tmp_path, capsys, monkeypatch):
    output = tmp_path / "out.png"
    monkeypatch.setattr("sys.argv", ["draw.atlas", str(tmp_path), str(output)])
    replace(scene(), simulated=False).save(tmp_path)
    with pytest.raises(SystemExit, match="unavailable"):
        await atlas.main()
    assert server.requests == 0 and not output.exists()
    scene().save(tmp_path)
    await atlas.main()
    assert output.read_bytes().startswith(b"\x89PNG")
    out, err = capsys.readouterr()
    assert "s $" in out and "0.012" in out and "leftover=0" in out
    assert SECRET not in out + err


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
    model = adapter()
    with pytest.raises(AtlasError, match=code) as exc:
        await model.draw(scene())
    await model.retry_cleanup()
    assert set(server.checked) == set(server.created) and not model.leftover
    assert exc.value.billing is billing and exc.value.reason == reason.lower()
    assert len(server.submits) == 1 and not server.cancelled
    assert SECRET not in str(exc.value) + caplog.text


@pytest.mark.parametrize("count", [1, 3, 7, 16])
async def test_jpeg_budget(server, count):
    from PIL.JpegImagePlugin import get_sampling

    rng = np.random.default_rng(25)
    bundle = scene()
    p = bundle.photos[0]
    p = replace(
        p,
        rgb=rng.integers(0, 256, p.rgb.shape, dtype=np.uint8),
        depth=rng.uniform(1, 4, p.depth.shape).astype(np.float32),
    )
    model = adapter()
    await model.draw(replace(bundle, photos=[p] * count))
    frames = json.loads(server.submits[0][1])["contextFrames"]
    assert len(frames) == count
    size = 0
    for f in frames:
        rgb = base64.b64decode(f["imageAsset"]["base64"])
        dep = base64.b64decode(f["depth"]["logDepthAsset"]["base64"])
        size += len(rgb) + len(dep)
        image = Image.open(io.BytesIO(rgb))
        assert image.format == "JPEG" and get_sampling(image) == 0
        assert image.size == Image.open(io.BytesIO(dep)).size
        k = f["camera"]["intrinsics"]
        assert k == frames[0]["camera"]["intrinsics"]
        scale = image.width / 1280
        assert scale == image.height / 720 <= 1
        assert [k[key] for key in ("fx", "fy", "cx", "cy")] == pytest.approx(
            np.array([1100, 1100, 620, 390]) * scale
        )
    assert 600_000 < size <= 1_300_000
    await model.retry_cleanup()


async def test_rate_retry_and_purge(server):
    server.statuses = [429] * 4
    model = adapter(120)
    await model.draw(scene())
    assert len(server.submits) == 5 and len(set(server.submits)) == 1
    assert server.now >= 28
    await model.retry_cleanup()


async def test_rate_limit_deadline_free(server):
    server.statuses = [429]
    model = adapter(5)
    with pytest.raises(AtlasError) as exc:
        await model.draw(scene())
    assert not exc.value.billed and len(server.submits) == 1
    assert not model.leftover


@pytest.mark.parametrize("mode", ["retry", "never", "trace", "retained"])
async def test_delete_backoff_and_missing_trace(server, mode, caplog):
    server.delete_failures = {"retry": 1, "never": 1000}.get(mode, 0)
    server.trace_error = mode == "trace"
    if mode == "retained":
        server.retained = "asset_result"
    model = adapter()
    picture = await model.draw(scene())
    assert picture.data and not server.deleted
    await model.retry_cleanup()
    assert bool(model.leftover) == (mode != "retry")
    if mode == "retry":
        assert len(server.deleted) > len(server.created) + 2 and server.now > 0
    if mode == "trace":
        assert "asset_result" in server.checked
    assert SECRET not in caplog.text and "sig=private" not in caplog.text


@pytest.mark.parametrize("known", [True, False])
async def test_crash_recovery_exact_match_only(server, known):
    model = adapter()
    await model.draw(scene())
    original = server.traces["op_1"]
    (camera,) = original["targetCameras"]
    pose = camera["extrinsics"]
    x, y, z = pose["position"]
    server.traces["other"] = dict(
        original, targetCameras=[dict(camera, extrinsics=dict(pose, position=[x, y + 0.001, z]))]
    )
    server.traces["old_task"] = {}
    # Atlas may return its own rounding of the same camera.
    original["targetCameras"] = [dict(camera, extrinsics=dict(pose, position=[x + 1e-7, y, z]))]
    server.traces["count"] = dict(original, contextFrames=[])
    server.pages = {
        "": {
            "operations": [
                {"id": "late", "createdAtSecs": 140},
                {"id": "other", "createdAtSecs": 115},
                {"id": "old_task", "createdAtSecs": 114},
            ],
            "nextPageToken": "next",
        },
        "next": {
            "operations": [
                {"id": "count", "createdAtSecs": 113},
                {"id": "op_1", "createdAtSecs": 111},
                {"id": "old", "createdAtSecs": 80},
            ]
        },
    }
    saved = AsyncMock()
    restarted = adapter(-10)
    restarted.on_operation = saved
    restarted.restore("op_1" if known else None, 100, 120, TARGET_CAMERA, 1)
    await restarted.retry_cleanup()
    assert not restarted.leftover and set(server.checked) == {
        *server.created,
        "asset_result",
        "out_depth",
    }
    if not known:
        saved.assert_awaited_once()
    assert len(server.submits) == 1


@pytest.mark.parametrize("matches", [0, 2])
async def test_unmatched_or_ambiguous_never_deletes(server, matches):
    model = adapter()
    await model.draw(scene())
    server.traces["other"] = server.traces["op_1"]
    server.pages = {
        "": {"operations": [{"id": i, "createdAtSecs": 111} for i in ["op_1", "other"][:matches]]}
    }
    restarted = adapter(-1)
    restarted.restore(None, 100, 120, TARGET_CAMERA, 1)
    await restarted.retry_cleanup()
    assert restarted.leftover and not server.deleted
    assert restarted.terminal == (matches == 0)


@pytest.mark.parametrize("cancel", [False, True])
async def test_stop_pending_operation_before_delete(server, monkeypatch, cancel):
    model = adapter()
    server.pending = True
    pending = asyncio.Event()

    async def wait(*_):
        pending.set()
        if not cancel:
            raise TimeoutError
        await asyncio.Event().wait()

    monkeypatch.setattr(atlas, "_backoff", wait)
    task = asyncio.create_task(model.draw(scene()))
    if cancel:
        await pending.wait()
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else AtlasError):
        await task
    monkeypatch.setattr(atlas, "_backoff", AsyncMock())
    assert not server.deleted
    await model.retry_cleanup()
    assert server.cancelled and not model.leftover and "asset_result" in server.checked


async def test_output_invalid_still_cleanup(server, caplog):
    server.output = io.BytesIO(b"broken")
    model = adapter()
    with pytest.raises(AtlasError) as exc:
        await model.draw(scene())
    assert exc.value.billed
    await model.retry_cleanup()
    assert not model.leftover and "asset_result" in server.checked
    assert "sig=private" not in caplog.text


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


async def test_signed_output_failure_private(server, caplog):
    model = adapter()
    server.signed = True
    with pytest.raises(AtlasError) as exc:
        await model.draw(scene())
    assert exc.value.billed
    await model.retry_cleanup()
    assert "asset_result" in server.checked
    text = caplog.text + "".join(traceback.format_exception(exc.value))
    assert "sig=private" not in text and SECRET not in text


async def test_known_done_output_lookup_failed_still_deletes_inputs(server):
    model = adapter()
    await model.draw(scene())
    server.missing_output = True
    await model.retry_cleanup()
    # The inline result already identified the output depth, but not the image.
    assert model.leftover == 1 and set(server.checked) == {*server.created, "out_depth"}


async def test_never_delete_from_an_operation_that_is_still_running(server):
    model = adapter()
    server.stuck = server.pending = True
    server.submits.append((model._key, b""))
    model.restore("op_1", 100, 120, TARGET_CAMERA, 1)
    await model.retry_cleanup()
    assert model.leftover and server.cancelled and server.polls > 2
    assert not server.deleted and not model.terminal


async def test_cancellation_during_rate_refusal_never_resubmits(server):
    model = adapter()
    server.statuses = [429]
    server.refused = True
    task = asyncio.create_task(model.draw(scene()))
    await server.started.wait()
    task.cancel()
    server.release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(server.submits) == 1 and not model.may_be_billed


async def test_budget_overflow_is_free_and_local(server, monkeypatch):
    monkeypatch.setattr(atlas, "_MAX_BYTES", 1)
    with pytest.raises(AtlasError) as exc:
        await adapter().draw(scene())
    assert not exc.value.billed and not server.requests


async def test_local_packing_can_finish_before_authorization_without_submitting(
    server, monkeypatch
):
    model = adapter()
    bundle = scene()
    encode = atlas._encode
    calls = []

    def count(photos):
        calls.append(len(photos))
        return encode(photos)

    monkeypatch.setattr(atlas, "_encode", count)
    discard = model.encode_ahead(bundle)
    try:
        assert await model._frames(bundle) == encode(model._ordered(bundle))
        assert not server.requests
        await model.draw(bundle)
        assert calls == [1] and len(server.submits) == 1
    finally:
        discard()
        await model.retry_cleanup()
    assert not model.leftover
