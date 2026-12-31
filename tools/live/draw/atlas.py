"""One Atlas adapter per claimed draw. Only the task submission can start paid work."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import os
import random
import re
import time
from asyncio import sleep
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic
from urllib.parse import quote
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

import aiohttp
import cv2
import numpy as np
from PIL import Image
from yarl import URL

from .contract import TARGET, Camera, ContextPhoto, DrawBundle, DrawError, ErrorCode, Model, Picture

_API = "https://api.atlas.worldlabs.ai/api/v2"
_SUBMIT = "/tasks:atlasGenerate?wait=true"
_PROMPT = "A photographic scene with natural colors and realistic textures."
_NEXT_MUTATION: WeakKeyDictionary[asyncio.AbstractEventLoop, float] = WeakKeyDictionary()
_RETRY = {429, 500, 502, 503, 504}
_RESPONSE_ERRORS = (
    aiohttp.ClientError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    OSError,
)
_LOG = logging.getLogger(__name__)


def prompt(n: int, scans: bool) -> str:
    if not n:
        return _PROMPT
    current = "photograph shows" if n == 1 else "photographs show"
    earlier = (
        "The earlier reference photographs show the same place at other times; "
        "people or things seen only in them may have moved. "
        if scans
        else ""
    )
    return (
        "An unedited photograph of this exact place at this moment. "
        f"The last {n} reference {current} this moment: every person seen there is "
        "in the place now, once, in that same place, pose and clothing, and is in this "
        "photograph too wherever the view reaches them. "
        f"{earlier}Natural light, sharp focus, real materials, small everyday imperfections."
    )


def _png(pixels: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def encode_depth(depth: np.ndarray) -> tuple[bytes, float, float]:
    """Planar metres to Atlas inverted log depth. Zero is reserved for no surface."""
    valid = depth > 0
    z = depth[valid].astype(np.float64)
    pixels = np.zeros(depth.shape, np.uint16)
    if not z.size:
        return _png(pixels), 1.0, 1.0  # Unused range, still required to be positive.
    near, far = float(z.min()), float(z.max())
    if near == far:
        pixels[valid] = 65535
    else:
        p = np.rint(65535 * (1 - np.log(z / near) / math.log(far / near)))
        pixels[valid] = np.maximum(1, p).astype(np.uint16)
    return _png(pixels), near, far


def decode_depth(data: bytes, z_min: float, z_max: float) -> np.ndarray:
    with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
        p = np.asarray(image)
    if p.dtype != np.uint16 or not 0 < z_min <= z_max < math.inf:
        raise ValueError("invalid log depth")
    z = z_min * (z_max / z_min) ** (1 - p / 65535.0)
    return np.where(p, z, 0).astype(np.float32)


def _camera(camera: Camera) -> dict:
    position, quaternion = camera.to_atlas("rub")
    return {
        "intrinsics": {k: getattr(camera, k) for k in ("width", "height", "fx", "fy", "cx", "cy")},
        "extrinsics": {"position": position, "quaternion": quaternion, "coordinateSystem": "rub"},
    }


def _same_request(request: dict, camera: dict, count: int) -> bool:
    # The record may round what was sent. A resting view moves by far more.
    # Other tasks on the account have other shapes, which never match.
    try:
        (sent,) = request["targetCameras"]
        pose, want = sent["extrinsics"], camera["extrinsics"]
        return (
            len(request["contextFrames"]) == count
            and pose["coordinateSystem"] == want["coordinateSystem"]
            and all(
                len(pose[k]) == len(want[k]) and np.allclose(pose[k], want[k], rtol=0, atol=1e-5)
                for k in ("position", "quaternion")
            )
            and all(
                math.isclose(sent["intrinsics"][k], v, abs_tol=1e-2)
                for k, v in camera["intrinsics"].items()
            )
        )
    except (KeyError, TypeError, ValueError):
        return False


class AtlasError(DrawError):
    """Retain the reservation for an uncertain charge. DrawError.billed is strictly boolean."""

    def __init__(self, code: ErrorCode, billing: bool | None, reason: str):
        super().__init__(code, billed=billing is not False)
        self.billing = billing
        self.reason = reason


def _http_error(
    status: int, data: bytes, billing: bool | None, *, submit: bool = False
) -> AtlasError:
    try:
        reason = json.loads(data).get("code")
    except (ValueError, AttributeError):
        reason = None
    # A definite refusal can't undo an earlier uncertain attempt. Concurrency
    # conflicts, unlike admission limits, may themselves have had side effects.
    if submit and (not 400 <= status < 500 or status == 409 or reason == "CONCURRENCY_CONFLICT"):
        billing = None
    if status == 429 and reason == "RATE_LIMIT_EXCEEDED":
        return AtlasError("unavailable", billing, "rate_limit_exceeded")
    if status == 403 and reason == "CONTENT_POLICY":
        return AtlasError("rejected", billing, "content_policy")
    if status == 412:
        return AtlasError("unavailable", billing, "purge_precondition_failed")
    code: ErrorCode = "provider_error"
    if status in (401, 402, 403, 404, 429, 451, 503):
        code = "unavailable"
    elif status in (400, 409, 422):
        code = "rejected"
    elif status == 504:
        code = "timeout"
    return AtlasError(code, billing, f"http_{status}")


def _operation_error(error: dict) -> AtlasError:
    for detail in error.get("details", []):
        if detail.get("@type") != "type.googleapis.com/google.rpc.ErrorInfo":
            continue
        reason = detail.get("reason")
        if reason == "CONTENT_POLICY":
            return AtlasError("rejected", None, "content_policy")
        if reason == "INVALID_INPUT":
            return AtlasError("rejected", False, reason.lower())
        if reason == "THROTTLED":
            return AtlasError("unavailable", False, "throttled")
        if reason == "EXECUTION_TIMEOUT":
            return AtlasError("timeout", None, "execution_timeout")
        if reason == "EXECUTION_FAILED":
            return AtlasError("provider_error", None, "execution_failed")
    return AtlasError("provider_error", None, "operation_failed")


def _retry_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return 0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0


async def _backoff(attempt: int, retry_after: str = "") -> None:
    await sleep(
        _retry_seconds(retry_after) or min(2 ** min(attempt, 4), 10) * random.uniform(0.5, 1)
    )


async def _pace() -> None:
    # Draws on this worker share eight starts per second. Recheck after every
    # wakeup, then reserve the next slot without yielding to another mutation.
    loop = asyncio.get_running_loop()
    while (wait := _NEXT_MUTATION.get(loop, 0) - monotonic()) > 0:
        await sleep(wait)
    _NEXT_MUTATION[loop] = monotonic() + 1 / 8


def _resource(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", value):
        raise ValueError("invalid resource id")
    return value


# JPEG and log-depth bytes together, before base64.
_TARGET_BYTES = 1_000_000
_MAX_BYTES = 1_300_000


def _encode(photos: list[ContextPhoto]) -> list[dict]:
    # All context windows are 1280x720. Use integral 16:9 sizes so both axes
    # have exactly the same scale. Measure about one megapixel across the set.
    units = min(80, max(1, round(math.sqrt(1_000_000 / (144 * len(photos))))))
    for attempt in range(2):
        frames = []
        size = 0
        for p in photos:
            rgb, depth = p.rgb, p.depth
            c = p.camera
            if units < 80:
                scale = units / 80
                c = Camera(
                    16 * units,
                    9 * units,
                    c.fx * scale,
                    c.fy * scale,
                    c.cx * scale,
                    c.cy * scale,
                    c.c2w,
                )
                rgb = cv2.resize(rgb, c.size, interpolation=cv2.INTER_AREA)
                depth = cv2.resize(depth, c.size, interpolation=cv2.INTER_NEAREST)
            out = io.BytesIO()
            Image.fromarray(rgb).save(out, "JPEG", quality=90, subsampling=0)
            image = out.getvalue()
            data, near, far = encode_depth(depth)
            size += len(image) + len(data)
            frames.append(
                {
                    "imageAsset": {"base64": base64.b64encode(image).decode()},
                    "depth": {
                        "logDepthAsset": {"base64": base64.b64encode(data).decode()},
                        "zMin": near,
                        "zMax": far,
                    },
                    "camera": _camera(c),
                }
            )
        corrected = min(80, max(1, int(units * math.sqrt(_TARGET_BYTES / size))))
        if corrected == units or attempt:
            if size > _MAX_BYTES:
                raise AtlasError("over_limit", False, "request_size")
            return frames
        units = corrected
    raise AssertionError("unreachable")


class Atlas:
    name: Model = "atlas"
    # With wait=true, no enhancement and no output depth, up to 16 can finish inline.
    max_photos = 16

    def __init__(self, job_id: UUID | str, deadline: datetime):
        if not str(job_id).strip() or deadline.utcoffset() is None:
            raise ValueError("expected a job ID and aware deadline")
        self._key = hashlib.sha256(str(job_id).encode()).hexdigest()
        self._deadline = deadline
        self._assets: set[str] = set()
        self._confirmed: set[str] = set()
        self._unresolved = False
        self._cleaning = False
        self._cancelled = False
        self._search: tuple[float, float, dict, int] | None = None
        self.operation: str | None = None
        self.terminal = False
        self.on_operation: Callable[[str, bool], Awaitable[None]] | None = None
        self._billing: bool | None = False
        self._used = False
        self._packed: tuple[DrawBundle, asyncio.Task[list[dict]]] | None = None
        try:
            self._cost = float(os.environ.get("ATLAS_USD_PER_PICTURE", ""))
        except ValueError:
            self._cost = math.nan

    @property
    def may_be_billed(self) -> bool:
        return self._billing is not False

    @property
    def leftover(self) -> int:
        return len(self._assets) + int(self._unresolved)

    @property
    def available(self) -> bool:
        key = os.environ.get("WORLDLABS_API_KEY", "")
        return (
            0 < self._cost < math.inf and key.isascii() and key.isprintable() and bool(key.strip())
        )

    def check_inputs(self, simulated: bool) -> None:
        if simulated is not True and os.environ.get("ATLAS_REAL_PHOTOS") != "on":
            raise AtlasError("unavailable", False, "real_photos_disabled")

    def estimate_usd(self, bundle: DrawBundle) -> float:
        self.check_inputs(bundle.simulated)
        if not self.available:
            raise AtlasError("unavailable", False, "configuration")
        if len(bundle.photos) > self.max_photos:
            raise AtlasError("over_limit", False, "context_limit")
        return self._cost

    async def _request(
        self,
        method: str,
        url: str | URL,
        headers: dict | None,
        *,
        path: str = "",
        body: dict | None = None,
    ) -> bytes:
        submit = path == _SUBMIT
        if submit and (not body or body.get("purgeContentOnOperationCompletion") is not True):
            raise AtlasError("rejected", False, "purge_required")
        payload = None
        if body is not None:
            payload = await asyncio.to_thread(json.dumps, body)
            headers = {**(headers or {}), "Content-Type": "application/json"}
        attempt = 0
        while True:
            if method != "GET":
                await _pace()
            if submit:
                if self._cancelled or datetime.now(UTC) >= self._deadline:
                    raise AtlasError("timeout", False, "deadline")
                self._billing = None
                self._unresolved = True
            try:
                async with self._http.request(
                    method,
                    url,
                    headers=headers,
                    data=payload,
                    allow_redirects=False,
                ) as response:
                    status = response.status
                    raw = await response.read()
                    after = response.headers.get("Retry-After", "")
            except (aiohttp.ClientError, TimeoutError):
                # A lost submission is uncertain. Never replay it.
                status = 0
            if not status:
                raise AtlasError("provider_error", self._billing, "transport")
            if 200 <= status < 300:
                return raw
            failure = _http_error(status, raw, False if submit else self._billing, submit=submit)
            if submit:
                if status == 429:
                    self._billing = False
                else:
                    self._billing = failure.billing
                self._unresolved = self._billing is not False
                if self._cancelled or status != 429:
                    raise failure
                if _retry_seconds(after) >= (self._deadline - datetime.now(UTC)).total_seconds():
                    raise AtlasError("timeout", False, "deadline")
            elif status not in _RETRY or attempt >= 2 or self._cleaning:
                raise failure
            await _backoff(attempt, after)
            attempt += 1

    async def _api(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"WLT-Api-Key": os.environ["WORLDLABS_API_KEY"]}
        if path == _SUBMIT:
            headers["Idempotency-Key"] = self._key
        raw = await self._request(method, _API + path, headers, path=path, body=body)
        return json.loads(raw) if raw and method != "DELETE" else {}

    def _ordered(self, bundle: DrawBundle) -> list[ContextPhoto]:
        return sorted(bundle.photos, key=lambda p: p.source == "live")

    def encode_ahead(self, bundle: DrawBundle) -> Callable[[], None]:
        """Local work only. Keep the submission behind authorization and the slot."""
        task = asyncio.create_task(asyncio.to_thread(_encode, self._ordered(bundle)))
        self._packed = bundle, task

        def discard() -> None:
            if not task.done():
                task.cancel()
            elif not task.cancelled():
                task.exception()  # Authorization could have failed while packing.
            self._packed = None

        return discard

    async def _frames(self, bundle: DrawBundle) -> list[dict]:
        if self._packed is not None and self._packed[0] is bundle:
            return await self._packed[1]
        return await asyncio.to_thread(_encode, self._ordered(bundle))

    async def _remember(self, operation: str, done: bool) -> None:
        self.operation = _resource(operation)
        self.terminal = done
        if self.on_operation:
            await self.on_operation(self.operation, done)

    async def _submit(self, body: dict) -> dict:
        op = await self._api("POST", _SUBMIT, body)
        await self._remember(op["id"], op.get("done") is True)
        return op

    async def _generate(self, bundle: DrawBundle) -> bytes:
        frames = await self._frames(bundle)
        live = sum(p.source == "live" for p in bundle.photos)
        body: dict = {
            "contextFrames": frames,
            "targetCameras": [_camera(bundle.target)],
            "returnDepth": False,
            "base64Outputs": True,
            "prompt": prompt(live, live < len(frames)),
            "enhancePrompt": False,
            "purgeContentOnOperationCompletion": True,
        }
        self._search = (
            int(time.time()),
            self._deadline.timestamp(),
            body["targetCameras"][0],
            len(frames),
        )
        pending = asyncio.create_task(self._submit(body))
        try:
            op = await asyncio.shield(pending)
        except asyncio.CancelledError:
            # A response can cross cancellation. Drain the ID, never resubmit.
            self._cancelled = True
            if self._unresolved:
                await asyncio.wait([pending], timeout=2)
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            raise
        attempt = 0
        while op["done"] is False:
            await _backoff(attempt)
            op = await self._api("GET", f"/operations/{self.operation}")
            attempt += 1
        if op["done"] is not True:
            raise AtlasError("provider_error", None, "invalid_operation")
        self.terminal = True
        if op.get("error") is not None:
            raise _operation_error(op["error"])
        self._billing = True
        frames = op["response"]["frames"]
        # Some replies include IDs alongside inline data. Keep those even
        # if the subsequent operation lookup fails.
        self._collect(frames, inputs=False)
        if len(frames) != 1:
            raise AtlasError("provider_error", True, "output_count")
        asset = frames[0]["imageAsset"]
        data = asset.get("base64")
        if data:
            return base64.b64decode(
                data.split(",", 1)[1] if data.startswith("data:") else data, validate=True
            )
        target = URL(asset["url"], encoded=True)
        if (
            target.scheme != "https"
            or target.user is not None
            or os.environ["WORLDLABS_API_KEY"] in asset["url"]
        ):
            raise AtlasError("provider_error", True, "invalid_signed_url")
        return await self._request("GET", target, None)

    def restore(
        self, operation: str | None, start: float, end: float, target: Camera, count: int
    ) -> None:
        self.operation = _resource(operation) if operation else None
        self._search = (start, end, _camera(target), count)
        self._unresolved = True

    async def _find_operation(self) -> None:
        assert self._search is not None
        start, end, target, count = self._search
        self.terminal = False
        matches: set[str] = set()
        tokens: set[str] = set()
        token = ""
        while token not in tokens:
            tokens.add(token)
            page = await self._api(
                "GET", "/operations?pageSize=50&pageToken=" + quote(token, safe="")
            )
            rows = page["operations"]
            for row in rows:
                if start <= row["createdAtSecs"] <= end:
                    oid = _resource(row["id"])
                    trace = await self._api("GET", f"/operations/{oid}:trace")
                    if _same_request(trace.get("request") or {}, target, count):
                        matches.add(oid)
            token = page.get("nextPageToken") or ""
            if not token or (rows and rows[-1]["createdAtSecs"] < start):
                if len(matches) == 1:
                    await self._remember(matches.pop(), False)
                elif not matches and time.time() >= end:
                    # No matching generation in a complete, closed window.
                    # Release the slot but keep deletion unconfirmed.
                    self.terminal = True
                return

    async def _stop(self) -> dict:
        path = f"/operations/{self.operation}"
        try:
            op = await self._api("GET", path)
        except (AtlasError, *_RESPONSE_ERRORS):
            if self.terminal:
                # The inline reply proved completion. Still clear the inputs
                # and keep retrying the missing output inventory.
                return {}
            raise
        if op.get("done") is False:
            await self._api(
                "POST", path + ":cancel", {"requestId": self._key, "reason": "Request ended."}
            )
            for attempt in range(4):
                op = await self._api("GET", path)
                if op.get("done") is True:
                    break
                await _backoff(attempt)
        if op.get("done") is not True:
            raise ValueError("operation not terminal")
        self.terminal = True
        return op

    async def _delete(self, asset: str) -> None:
        path = "/assets/" + asset
        try:
            await self._api("DELETE", path)
        except AtlasError as error:
            if error.reason != "http_404":
                return
        else:
            try:
                await self._api("GET", path)
            except AtlasError as error:
                if error.reason != "http_404":
                    return
            else:
                return
        self._confirmed.add(asset)
        self._assets.discard(asset)

    async def _cleanup(self) -> None:
        if self._unresolved:
            if not self.operation:
                await self._find_operation()
            if not self.operation:
                return
            op = await self._stop()
            missing = False
            try:
                trace = await self._api("GET", f"/operations/{self.operation}:trace")
                inputs = trace["request"]["contextFrames"]
                missing = not self._search or len(inputs) != self._search[3]
                missing |= not self._collect(inputs, inputs=True)
            except (AtlasError, *_RESPONSE_ERRORS):
                missing = True
            try:
                outputs = (op.get("response") or {}).get("frames", [])
                missing |= not self._collect(outputs, inputs=False)
                if not outputs and not op.get("error") and not op.get("cancelled"):
                    missing = True
            except _RESPONSE_ERRORS:
                missing = True
            self._unresolved = missing
        pending = list(self._assets)
        for i in range(0, len(pending), 4):
            await asyncio.gather(*(self._delete(asset) for asset in pending[i : i + 4]))

    def _collect(self, frames: list, *, inputs: bool) -> bool:
        complete = True
        for frame in frames:
            if not isinstance(frame, dict):
                complete = False
                continue
            depth = frame.get("depth") or {}
            if not isinstance(depth, dict):
                complete = False
                depth = {}
            for field, required in (
                (frame.get("imageAsset"), True),
                (frame.get("maskAsset"), False),
                (depth.get("logDepthAsset"), inputs),
                (depth.get("confidenceAsset"), False),
            ):
                if field is None and not required:
                    continue
                if not isinstance(field, dict) or not field.get("assetId"):
                    complete = False
                    continue
                try:
                    asset = _resource(field["assetId"])
                except (ValueError, TypeError):
                    complete = False
                    continue
                if asset not in self._confirmed:
                    self._assets.add(asset)
        return complete

    async def retry_cleanup(self) -> None:
        if not self.leftover:
            return
        self._cleaning = True
        try:
            async with (
                asyncio.timeout(60),
                aiohttp.ClientSession(
                    cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=5)
                ) as self._http,
            ):
                for attempt in range(4):
                    if attempt:
                        await _backoff(attempt - 1)
                    try:
                        await self._cleanup()
                    except (AtlasError, *_RESPONSE_ERRORS):
                        pass
                    if not self.leftover:
                        return
        except TimeoutError:
            pass
        finally:
            if self.leftover:
                _LOG.error("Atlas asset deletion unconfirmed: %d", self.leftover)

    async def draw(self, bundle: DrawBundle) -> Picture:
        cost = self.estimate_usd(bundle)
        try:
            bundle.validate()
        except ValueError:
            raise AtlasError("invalid_bundle", False, "validation") from None
        if self._used:
            raise AtlasError("rejected", self._billing, "already_submitted")
        self._used = True
        remaining = (self._deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise AtlasError("timeout", False, "deadline")
        started = time.monotonic()
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as self._http:
            try:
                async with asyncio.timeout(remaining):
                    data = await self._generate(bundle)
                    return Picture(data, *TARGET, time.monotonic() - started, cost, "atlasGenerate")
            except TimeoutError:
                failure = AtlasError("timeout", self._billing, "deadline")
            except (Image.DecompressionBombError, *_RESPONSE_ERRORS):
                # Never propagate response bodies, signed URLs or HTTP exception request headers.
                code: ErrorCode = "invalid_output" if self._billing else "provider_error"
                failure = AtlasError(code, self._billing, "invalid_response")
        raise failure


async def main() -> None:
    parser = argparse.ArgumentParser(description="Draw a saved bundle with Atlas")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    model = Atlas(uuid4(), datetime.now(UTC) + timedelta(seconds=600))
    try:
        try:
            picture = await model.draw(DrawBundle.load(args.bundle))
            with Image.open(io.BytesIO(picture.data)) as image:
                image.save(args.output, "PNG")
        finally:
            await model.retry_cleanup()
    except DrawError as exc:
        raise SystemExit(f"{exc.code} leftover={model.leftover}") from None
    print(f"{picture.seconds:.2f}s ${picture.cost_usd:.6f} leftover={model.leftover}")


if __name__ == "__main__":
    asyncio.run(main())
