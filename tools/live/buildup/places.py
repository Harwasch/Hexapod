"""Fuse registered startup views across visits under one conditional tile ID."""

import asyncio
import io
import struct
from typing import Any

import aiohttp
import numpy as np
from livekit.rtc.participant import PublishDataError
from PIL import Image

from buildup.geometry import Frame, fit, supported_depth
from buildup.worker import Writer, bounds, intrinsics, valid_pose
from link import scene_headers

KEY = "tile:place"
Row = dict[str, Any]


def unpack(row: Row, blob: bytes) -> Frame:
    tag, w, h, *k = struct.unpack_from("<4sHH4f", blob)
    pose = np.array(row["pose"])
    if tag != b"T2KF" or not valid_pose(pose) or not 0 < w <= 160 or not 0 < h <= 120:
        raise ValueError("Invalid registration view")
    depth = np.frombuffer(blob, "<u2", offset=24, count=w * h).reshape(h, w)
    with Image.open(io.BytesIO(blob[24 + 2 * w * h :]), formats=["JPEG"]) as image:
        if max(image.size) > 2048:
            raise ValueError("Oversized view")
        # Full-resolution keyframes (Quality Fast) reach 2048 px. Normalized
        # intrinsics keep the camera model when the photo is shrunk.
        view = image.convert("RGB")
        if max(view.size) > 1024:
            view.thumbnail((1024, 1024))
        rgb = np.asarray(view)
    return Frame(
        row["evidenceRefs"][0],
        row.get("deviceMs") or 0,
        pose,
        intrinsics({"k": k}),
        supported_depth(depth),
        rgb,
    )


def fuse(patches: list[tuple[Row, bytes]]) -> tuple[Row, bytes]:
    cloud = fit([unpack(row, body).samples() for row, body in patches])
    return {
        "id": KEY,
        "class": "spz",
        "layer": "photo",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": bounds(cloud.means),
        "provenance": "inferred",
        "evidenceRefs": [row["id"] for row, _ in patches],
    }, cloud.spz()


async def rebuild(writer: Writer, http: aiohttp.ClientSession, rows: list[Row]) -> None:
    selected = sorted(
        (e for e in rows if e["class"] == "keyframe" and ":start" in e["id"]),
        key=lambda e: e["version"],
    )[-12:]
    old = next((e for e in rows if e["id"] == KEY), None)
    if not selected or (
        old
        and [r for r in old["evidenceRefs"] if r.startswith("kf:")] == [e["id"] for e in selected]
    ):
        return
    patches = []
    for item in selected:
        async with http.get(writer.scene + "/previews/" + str(item["version"])) as r:
            r.raise_for_status()
            patches.append((item, await r.read()))
    element, blob = await asyncio.to_thread(fuse, patches)
    await writer.commit(element, blob, old["version"] if old else 0)


async def follow(writer: Writer) -> None:
    """A parked camera can keep a worker alive across many scan starts."""
    previous = None
    async with aiohttp.ClientSession(headers=scene_headers()) as http:
        while True:
            try:
                async with http.get(writer.scene + "/sensors") as response:
                    response.raise_for_status()
                    roster = await response.json()
                    writer.roster = {row["id"] for row in roster}
                    writer.roster_until = asyncio.get_running_loop().time() + 6
                    phones = {row["id"] for row in roster if row["kind"] == "phone"}
                if phones != previous:
                    if previous is not None:
                        writer.retired.update(previous - phones)
                    async with http.get(writer.scene + "/elements") as response:
                        response.raise_for_status()
                        await rebuild(writer, http, await response.json())
                    previous = phones
            except (
                PublishDataError,
                aiohttp.ClientError,
                TimeoutError,
                OSError,
                ValueError,
                struct.error,
            ):
                writer.roster.clear()
                # A concurrent correction can win. Re-read durable inputs on retry.
            await asyncio.sleep(3)
