"""Deferred readout from simulated camera storage, then the v1 matched upload."""

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from fractions import Fraction

import av
import httpx
import numpy as np
from drone_files import Clip, Picture, bundle, describe
from preview import place_pose
from score import load_run


def record(binary, site, directory, leg, lens, origin):
    # Only continuous stretches of recorded, visually registered video can form
    # a clip. Do not bridge a lost lock or invent a missing video timestamp.
    timeline, samples = load_run(directory)
    by_id = {s["id"]: s for s in samples if s.get("bound") and s.get("camera")}
    spans = [[]]
    for e in timeline:
        if "id" not in e:
            continue
        if e["record"] and e["id"] in by_id:
            spans[-1].append(e)
        elif spans[-1]:
            spans.append([])
    with subprocess.Popen(
        [binary, "originals", site], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as camera:
        for i, span in enumerate(spans):
            if len(span) < 3:
                continue
            path = directory / f"original-{i}.mov"
            log = []
            with av.open(str(path), "w") as out:
                video = out.add_stream("libx265", rate=12)
                video.width, video.height = 1920, 1080
                video.pix_fmt = "yuv420p"
                video.codec_context.thread_count = 1
                video.codec_context.time_base = Fraction(1, 1000000)
                video.options = {
                    "preset": "ultrafast",
                    "tune": "zerolatency",
                    "x265-params": "pools=none:frame-threads=1:crf=14:log-level=error",
                }
                for exposure in span:
                    camera.stdin.write(json.dumps(exposure["camera"]).encode() + b"\n")
                    camera.stdin.flush()
                    raw = camera.stdout.read(1920 * 1080 * 3)
                    rgb = np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3)
                    picture = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                    picture.pts = round((exposure["time"] - span[0]["time"]) * 1000000)
                    for packet in video.encode(picture):
                        out.mux(packet)
                    item = by_id[exposure["id"]]
                    pose = item["camera"]
                    log.append(
                        Picture(
                            round(item["time"] * 1e6),
                            tuple(
                                place_pose(pose["position"] + pose["rotation"], origin)
                            ),
                            tuple(lens),
                        )
                    )
                for packet in video.encode():
                    out.mux(packet)
            # All pairs were independently identified by the aircraft counter
            # and hash of the access unit returned by the phone's adapter.
            yield Clip(path, leg, log, [(i, i) for i in range(len(span))])
        camera.stdin.close()
        if camera.wait():
            raise RuntimeError("Camera readout failed")


def upload(api, root, config, clips):
    scan_id = config["start"]["scanId"]
    match = api(
        "POST",
        config["path"] + "/drone/match",
        {
            "scanId": scan_id,
            "sensorId": config["sensor"],
            "clips": [describe(c) for c in clips],
        },
    )
    target = root / "capture.hexcap"
    bundle(target, clips, match["clips"], datetime.now(UTC), "Simulated Neo 2")
    entry = api(
        "PUT", "/captures/bundles/" + scan_id, {"name": "Neo 2", "kind": "video"}
    )
    assert entry["id"] == match["captureId"]
    base = "/captures/" + entry["id"]
    file = api(
        "PUT",
        base + "/bundle-upload",
        {
            "filename": target.name,
            "contentType": "application/x-hex-capture",
            "bytes": target.stat().st_size,
        },
    )
    url = base + "/files/" + file["id"]
    parts = []
    first = 1
    with target.open("rb") as src, httpx.Client(trust_env=False, timeout=20) as client:
        while first:
            window = api("POST", url + "/parts", {"firstPartNumber": first})
            for part in window["parts"]:
                if not part["url"].startswith(
                    "http://127.0.0.1:" + os.environ["DRONE_API_PORT"] + "/part/"
                ):
                    raise ValueError("Nonlocal upload")
                reply = client.put(
                    part["url"],
                    headers={
                        "Authorization": "Bearer " + os.environ["API_WRITE_TOKEN"]
                    },
                    content=src.read(window["partSize"]),
                )
                if not reply.is_success:
                    raise RuntimeError(f"Local storage returned {reply.status_code}")
                parts.append(
                    {"partNumber": part["partNumber"], "etag": reply.headers["etag"]}
                )
            first = window.get("nextPartNumber")
        assert not src.read(1)
    done = api("POST", url + "/complete", {"parts": parts})
    assert done["bytes"] == target.stat().st_size
    log = api("GET", config["path"] + "/drone/" + config["sensor"])
    assert log["stopped"]
    return {
        "captureId": entry["id"],
        "bytes": done["bytes"],
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "matched": sum(len(c["logIndices"]) for c in match["clips"]),
        "worstUs": max(c["worstUs"] for c in match["clips"]),
    }
