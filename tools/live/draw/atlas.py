"""One Atlas adapter per claimed draw. Only the task submission can start paid work."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import math
import os
import random
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from uuid import UUID

import aiohttp
import numpy as np
from PIL import Image
from yarl import URL

from .contract import TARGET, Camera, DrawBundle, DrawError, ErrorCode, Model, Picture

_API = "https://api.atlas.worldlabs.ai/api/v2"
_SUBMIT = "/tasks:atlasGenerate?wait=true"
# Atlas wants content only. Keeping this wording unchanged permits completion at submission.
_PROMPT = "A photographic scene with natural colors and realistic textures."
_RETRY = {429, 500, 503, 504}
_RESPONSE_ERRORS = (
    aiohttp.ClientError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    OSError,
)
_LOG = logging.getLogger(__name__)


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
        if reason in ("CONTENT_POLICY", "INVALID_INPUT"):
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
    await asyncio.sleep(delay)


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
        self._pending: str | None = None
        self._billing: bool | None = False
        self._used = False
        try:
            self._cost = float(os.environ.get("ATLAS_USD_PER_PICTURE", ""))
        except ValueError:
            self._cost = math.nan

    @property
    def available(self) -> bool:
        key = os.environ.get("WORLDLABS_API_KEY", "")
        return (
            0 < self._cost < math.inf and key.isascii() and key.isprintable() and bool(key.strip())
        )

    def estimate_usd(self, bundle: DrawBundle) -> float:
        if not self.available:
            raise AtlasError("unavailable", False, "configuration")
        if len(bundle.photos) > self.max_photos:
            raise AtlasError("over_limit", False, "context_limit")
        return self._cost

    async def _api(self, method: str, path: str, body: dict | None = None) -> dict:
        submit = path == _SUBMIT
        headers = {"WLT-Api-Key": os.environ["WORLDLABS_API_KEY"]}
        if submit:
            headers["Idempotency-Key"] = self._key
        # Never replay an upload mutation. Only keyed submission/cancel and reads are safe.
        retry = submit or method == "GET" or path.endswith(":cancel")
        for attempt in range(3):
            previous = self._billing
            if submit:
                self._billing = None
            after = ""
            try:
                async with self._http.request(
                    method, _API + path, headers=headers, json=body, allow_redirects=False
                ) as response:
                    status = response.status
                    data = await response.read()
                    after = response.headers.get("Retry-After", "")
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, TimeoutError):
                failure = AtlasError("provider_error", self._billing, "transport")
            else:
                if 200 <= status < 300:
                    return json.loads(data) if data and method != "DELETE" else {}
                failure = _http_error(status, data, previous, submit=submit)
                self._billing = failure.billing
                if status not in _RETRY:
                    raise failure
            if not retry or attempt == 2:
                raise failure
            await _backoff(attempt, after)
        raise AssertionError("unreachable")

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
        async with self._http.request(
            method, target, data=data, headers=headers, allow_redirects=False
        ) as response:
            result = await response.read()
            if not 200 <= response.status < 300:
                raise _http_error(response.status, result, self._billing)
            return result

    async def _upload(self, name: str, data: bytes) -> dict:
        asset = await self._api("POST", "/assets", {"asset": {"displayName": name}})
        asset_id = _resource(asset["id"])
        self._assets.append(asset_id)
        # Operation purge never covers library assets. Check account retention BEFORE the PUT.
        if asset.get("transient") is not True:
            raise AtlasError("unavailable", False, "purge_precondition_failed")
        path = "/assets/" + asset_id
        upload = await self._api(
            "POST",
            path + ":createUploadUrl",
            {"contentType": "image/png", "contentLength": len(data)},
        )
        await self._signed(upload["method"], upload["uploadUrl"], data, upload["headers"])
        ready = await self._api("POST", path + ":completeUpload", {})
        if ready.get("transient") is not True:
            raise AtlasError("unavailable", False, "purge_precondition_failed")
        if ready["state"] != "READY" or ready["id"] != asset_id:
            raise AtlasError("provider_error", False, "upload_failed")
        return {"assetId": asset_id}

    async def _generate(self, bundle: DrawBundle) -> bytes:
        frames = []
        for photo in bundle.photos:
            image = await self._upload("image.png", await asyncio.to_thread(_png, photo.rgb))
            data, near, far = await asyncio.to_thread(encode_depth, photo.depth)
            depth = await self._upload("depth.png", data)
            frames.append(
                {
                    "imageAsset": image,
                    "depth": {"logDepthAsset": depth, "zMin": near, "zMax": far},
                    "camera": _camera(photo.camera),
                }
            )
        op = await self._api(
            "POST",
            _SUBMIT,
            {
                "contextFrames": frames,
                "targetCameras": [_camera(bundle.target)],
                "returnDepth": False,
                "purgeContentOnOperationCompletion": True,
                "prompt": _PROMPT,
                "enhancePrompt": False,
            },
        )
        self._pending = "/operations/" + _resource(op["id"])
        attempt = 0
        while op["done"] is False:
            await _backoff(attempt)
            op = await self._api("GET", self._pending)
            attempt += 1
        if op["done"] is not True:
            raise AtlasError("provider_error", None, "invalid_operation")
        self._pending = None
        if op.get("error") is not None:
            raise _operation_error(op["error"])
        self._billing = True
        frames = op["response"]["frames"]
        self._record_outputs(frames)
        if len(frames) != 1:
            raise AtlasError("invalid_output", True, "frame_count")
        return await self._signed("GET", frames[0]["imageAsset"]["url"])

    def _record_outputs(self, frames: list[dict]) -> None:
        for frame in frames:
            self._assets.append(_resource(frame["imageAsset"]["assetId"]))

    async def _cleanup(self) -> None:
        if self._pending:
            try:
                async with asyncio.timeout(5):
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

        limit = asyncio.Semaphore(4)

        async def delete(asset: str) -> None:
            try:
                async with limit, asyncio.timeout(3):
                    await self._api("DELETE", "/assets/" + asset)
            except (AtlasError, *_RESPONSE_ERRORS):
                _LOG.warning("Atlas asset deletion unconfirmed")

        await asyncio.gather(*(delete(asset) for asset in self._assets))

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
