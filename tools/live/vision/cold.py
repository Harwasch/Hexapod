"""Time a dedicated test deployment from scale zero through its first live patch."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import cv2
import modal
import numpy as np

from vision.bench import Sink, gravity_up
from vision.worker import KEY_MS, MODEL_SIDE, STEP, Browser, Key, Vision, jpeg


def containers(app_id: str) -> list[str]:
    rows = json.loads(
        subprocess.check_output(["modal", "container", "list", "--app-id", app_id, "--json"])
    )
    return [row["container_id"] for row in rows]


async def measure(folder: Path, app_id: str, count: int, portrait: bool) -> None:
    name = os.environ["LIVE_VISION_APP"]
    apps = json.loads(
        await asyncio.to_thread(lambda: subprocess.check_output(["modal", "app", "list", "--json"]))
    )
    if not name.startswith("worldops-live-vision-test-") or not any(
        a["app_id"] == app_id and a["description"] == name and a["state"] == "deployed"
        for a in apps
    ):
        raise ValueError("Expected your own running vision test app")
    truth = json.loads((folder / "truth.json").read_text())
    keys: list[Key] = []
    for ms in sorted(map(int, truth)):
        if keys and ms - keys[-1].ms < KEY_MS:
            continue
        image = cv2.imread(str(folder / f"{ms}.jpg"))
        if image is None:
            raise ValueError(f"Missing RGB at {ms}")
        pose = np.array(truth[str(ms)]).reshape(4, 4)
        if portrait:
            from vision.surface import clockwise

            image = np.rot90(image, -1)
            pose = clockwise(pose)
        keys.append(Key(ms, jpeg(image[:, :, ::-1], MODEL_SIDE), portrait, gravity_up(pose)))
        if len(keys) == STEP:
            break
    used = set()
    for i in range(count):
        sink = Sink()
        sink.folder, sink.portrait = folder, portrait
        for key in keys:
            sink.keep(key.ms)
        deadline = time.monotonic() + 180
        while containers(app_id):
            if time.monotonic() > deadline:
                raise TimeoutError("Test app still busy")
            await asyncio.sleep(5)
        client = modal.Cls.from_name(name, "Vision")()

        async def remote(images: list[bytes], metric: bool, client=client) -> bytes:
            return await client.window.remote.aio(images, metric, False)

        worker = Vision(sink, remote)  # type: ignore[arg-type]
        b = Browser()
        b.camera.k = sink.camera.past[-1][1]
        start = time.monotonic()
        await worker.wake()
        ready = time.monotonic()
        data = await remote([k.jpeg for k in keys], True)
        end = time.monotonic()
        await worker.place("bench", b, keys, data)
        ids = containers(app_id)
        if len(ids) != 1 or ids[0] in used or sink.first is None:
            raise RuntimeError("Missing patch or unverified cold container")
        used.add(ids[0])
        print(
            json.dumps(
                {
                    "container": ids[0],
                    "wake_s": ready - start,
                    "window_s": end - start,
                    "patch_s": sink.first - start,
                }
            ),
            flush=True,
        )
        if i + 1 < count:
            await asyncio.sleep(32)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("frames", type=Path)
    parser.add_argument("app_id")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--portrait", action="store_true")
    args = parser.parse_args()
    asyncio.run(measure(args.frames, args.app_id, args.count, args.portrait))
