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
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic
from urllib.parse import quote
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

import aiohttp
import numpy as np
from PIL import Image
from yarl import URL

from .contract import TARGET, Camera, ContextPhoto, DrawBundle, DrawError, ErrorCode, Model, Picture

_API = "https://api.atlas.worldlabs.ai/api/v2"
_SUBMIT = "/tasks:atlasGenerate?wait=true"
_PROMPT = "A photographic scene with natural colors and realistic textures."
_INLINE_LIMIT = 10 * 1024**2  # Strictly smaller, measured before base64 encoding.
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


async def _backoff(attempt: int, retry_after: str = "") -> None:
    delay = min(2 ** min(attempt, 4), 10) * random.uniform(0.5, 1)
    if retry_after:
        try:
            seconds = float(retry_after)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (TypeError, ValueError, OverflowError):
                seconds = 0
        delay = max(delay, seconds)
    await sleep(delay)


async def _pace() -> None:
    # Draws on this worker share eight starts per second. Recheck after every
    # wakeup, then reserve the next slot without yielding to another upload.
    loop = asyncio.get_running_loop()
    while (wait := _NEXT_MUTATION.get(loop, 0) - monotonic()) > 0:
        await sleep(wait)
    _NEXT_MUTATION[loop] = monotonic() + 1 / 8


def _resource(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        raise ValueError("invalid resource id")
    return value


class Atlas:
    name: Model = "atlas"
    # With wait=true, no enhancement and no output depth, up to 16 can finish inline.
    max_photos = 16

    def __init__(self, job_id: UUID | str, deadline: datetime):
        if not str(job_id).strip() or deadline.utcoffset() is None:
            raise ValueError("expected a job ID and aware deadline")
        self._key = hashlib.sha256(str(job_id).encode()).hexdigest()
        self._deadline = deadline
        self._assets: list[str] = []
        self._transient: bool | None = None
        self._pending: str | None = None
        self._billing: bool | None = False
        self._used = False
        try:
            self._cost = float(os.environ.get("ATLAS_USD_PER_PICTURE", ""))
        except ValueError:
            self._cost = math.nan

    @property
    def leftover(self) -> int:
        return len(self._assets)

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
        data: bytes | None = None,
    ) -> bytes:
        submit = path == _SUBMIT
        cleanup = method == "DELETE" or (method == "GET" and path.startswith("/assets/"))
        started = False

        async def send() -> tuple[int, bytes, str]:
            nonlocal started
            if method != "GET":
                await _pace()
            # Cleanup has its own bounded window, even if the job just expired.
            if (
                attempt
                and not cleanup
                and not path.endswith(":cancel")
                and datetime.now(UTC) >= self._deadline
            ):
                raise AtlasError("timeout", self._billing, "deadline")
            started = True
            if submit:
                self._billing = None
            async with self._http.request(
                method,
                url,
                headers=headers,
                json=body,
                data=data,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=1.5) if cleanup else self._http.timeout,
            ) as response:
                raw = await response.read()
                if path == "/assets" and 200 <= response.status < 300:
                    # Even a malformed or non-transient asset needs deletion.
                    self._assets.append(json.loads(raw)["id"])
                if submit and 200 <= response.status < 300:
                    self._track(json.loads(raw))
                return response.status, raw, response.headers.get("Retry-After", "")

        replayable = submit or method in ("GET", "DELETE") or path.endswith(":cancel")
        for attempt in range(3):
            started = False
            previous = self._billing
            after = ""
            try:
                if path == "/assets" or submit:
                    # A cancelled POST may have succeeded. Drain the response for
                    # its asset or operation ID, without resubmitting.
                    pending = asyncio.create_task(send())
                    try:
                        status, raw, after = await asyncio.shield(pending)
                    except asyncio.CancelledError:
                        if started:
                            await asyncio.wait([pending], timeout=2)
                        if not pending.done():
                            pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                        if started and (pending.cancelled() or pending.exception()):
                            _LOG.warning("Atlas creation unconfirmed")
                        raise
                else:
                    status, raw, after = await send()
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, TimeoutError):
                failure = AtlasError("provider_error", self._billing, "transport")
            else:
                if 200 <= status < 300:
                    return raw
                failure = _http_error(status, raw, previous, submit=submit)
                if submit:
                    self._billing = failure.billing
                if status not in _RETRY:
                    raise failure
            # A rate refusal didn't run. Other upload failures can be ambiguous.
            if attempt == 2 or (not replayable and failure.reason != "rate_limit_exceeded"):
                raise failure
            await _backoff(attempt, after)
        raise AssertionError("unreachable")

    async def _api(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"WLT-Api-Key": os.environ["WORLDLABS_API_KEY"]}
        if path == _SUBMIT:
            headers["Idempotency-Key"] = self._key
        raw = await self._request(method, _API + path, headers, path=path, body=body)
        return json.loads(raw) if raw and method != "DELETE" else {}

    async def _signed(
        self, method: str, url: str, data: bytes | None = None, headers: dict | None = None
    ) -> bytes:
        # Preserve the signature byte-for-byte. No session credentials, cookies or redirects.
        target = URL(url, encoded=True)
        if (
            method not in ("GET", "PUT")
            or target.scheme != "https"
            or target.user is not None
            or any(h.lower() == "wlt-api-key" for h in headers or {})
            or os.environ["WORLDLABS_API_KEY"] in url + str(headers)
        ):
            raise AtlasError("provider_error", self._billing, "invalid_signed_url")
        return await self._request(method, target, headers, data=data)

    def _check_transient(self, asset: dict) -> None:
        transient = asset.get("transient", False)
        if type(transient) is not bool or (
            self._transient is not None and transient is not self._transient
        ):
            raise AtlasError("unavailable", False, "purge_precondition_failed")
        self._transient = transient

    async def _upload(self, name: str, data: bytes, *, inline: bool = False) -> dict:
        fields = {"displayName": name}
        if inline and len(data) < _INLINE_LIMIT:
            fields["base64"] = base64.b64encode(data).decode("ascii")
        asset = await self._api("POST", "/assets", {"asset": fields})
        asset_id = _resource(asset["id"])
        self._check_transient(asset)
        if "base64" not in fields:
            path = "/assets/" + asset_id
            upload = await self._api(
                "POST",
                path + ":createUploadUrl",
                {"contentType": "image/png", "contentLength": len(data)},
            )
            await self._signed(upload["method"], upload["uploadUrl"], data, upload["headers"])
            asset = await self._api("POST", path + ":completeUpload", {})
            self._check_transient(asset)
        if asset["state"] != "READY" or asset["id"] != asset_id:
            raise AtlasError("provider_error", False, "upload_failed")
        return {"assetId": asset_id}

    def _ordered(self, bundle: DrawBundle) -> list[ContextPhoto]:
        # In simulated moves Atlas more often drew the new position with live views last.
        return sorted(bundle.photos, key=lambda p: p.source == "live")

    async def _frames(self, bundle: DrawBundle) -> list[dict]:
        photos = self._ordered(bundle)
        rgb = await asyncio.to_thread(_png, photos[0].rgb)
        first = await self._upload("image.png", rgb)
        limit = asyncio.Semaphore(4)

        async def frame(index: int, photo: ContextPhoto) -> dict:
            async with limit:
                image = first
                if index:
                    image = await self._upload(
                        "image.png",
                        await asyncio.to_thread(_png, photo.rgb),
                        inline=True,
                    )
                data, near, far = await asyncio.to_thread(encode_depth, photo.depth)
                depth = await self._upload("depth.png", data, inline=True)
                return {
                    "imageAsset": image,
                    "depth": {"logDepthAsset": depth, "zMin": near, "zMax": far},
                    "camera": _camera(photo.camera),
                }

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(frame(i, p)) for i, p in enumerate(photos)]
        except ExceptionGroup as errors:
            # Siblings have stopped and all in-flight creates have been drained.
            raise errors.exceptions[0] from None
        return [task.result() for task in tasks]

    def _track(self, op: dict) -> None:
        self._pending = "/operations/" + _resource(op["id"])
        if op["done"] is True:
            self._pending = None
            if op.get("error") is None:
                self._billing = True
                self._record_outputs(op["response"]["frames"])

    async def _generate(self, bundle: DrawBundle) -> bytes:
        frames = await self._frames(bundle)
        live = sum(p.source == "live" for p in bundle.photos)
        body = {
            "contextFrames": frames,
            "targetCameras": [_camera(bundle.target)],
            "returnDepth": False,
            "prompt": prompt(live, live < len(bundle.photos)),
            "enhancePrompt": False,
        }
        if self._transient:
            body["purgeContentOnOperationCompletion"] = True
        op = await self._api("POST", _SUBMIT, body)
        attempt = 0
        while op["done"] is False:
            await _backoff(attempt)
            assert self._pending
            op = await self._api("GET", self._pending)
            self._track(op)
            attempt += 1
        if op["done"] is not True:
            raise AtlasError("provider_error", None, "invalid_operation")
        if op.get("error") is not None:
            raise _operation_error(op["error"])
        frames = op["response"]["frames"]
        if len(frames) != 1:
            raise AtlasError("invalid_output", True, "frame_count")
        return await self._signed("GET", frames[0]["imageAsset"]["url"])

    def _record_outputs(self, frames: list[dict]) -> None:
        for frame in frames:
            asset_id = frame["imageAsset"]["assetId"]
            self._assets.append(asset_id)
            _resource(asset_id)

    async def _cleanup(self) -> None:
        if self._pending:
            try:
                async with asyncio.timeout(2):
                    op = await self._api(
                        "POST",
                        self._pending + ":cancel",
                        {"requestId": self._key, "reason": "Request ended."},
                    )
                    # Cancellation can race with success. Collect the output ID in that case.
                    while op.get("done") is not True:
                        op = await self._api("GET", self._pending)
                        if op["done"] is False:
                            await _backoff(0)
                    if op.get("response"):
                        self._record_outputs(op["response"]["frames"])
            except (AtlasError, *_RESPONSE_ERRORS):
                _LOG.warning("Atlas cancellation unconfirmed")

        # The supervisor allows 12 s: 2 to drain a POST, 2 to cancel, 5 to delete
        # and 2 to report. The worker can retry leftovers outside this deadline.
        try:
            async with asyncio.timeout(5):
                await self._delete_assets()
        except TimeoutError:
            pass

    async def _delete_assets(self) -> None:
        async def delete(asset: str) -> None:
            if not asset or asset in (".", ".."):
                return
            try:
                path = "/assets/" + quote(asset, safe="")
            except _RESPONSE_ERRORS:
                return
            try:
                await self._api("DELETE", path)
                deleted = True
            except AtlasError as exc:
                deleted = exc.reason == "http_404"
            except _RESPONSE_ERRORS:
                deleted = False
            try:
                await self._api("GET", path)
            except AtlasError as exc:
                if deleted and exc.reason == "http_404":
                    self._assets.remove(asset)
            except _RESPONSE_ERRORS:
                pass

        await asyncio.gather(*(delete(asset) for asset in self._assets))

    async def retry_cleanup(self) -> None:
        if not self.leftover:
            return
        try:
            async with (
                asyncio.timeout(60),
                aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as self._http,
            ):
                attempt = 0
                while self.leftover:
                    await _backoff(attempt)
                    await self._delete_assets()
                    attempt += 1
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
            finally:
                cleanup = asyncio.create_task(self._cleanup())
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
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
