"""The generated config contains credentials. Write only to a private runtime directory."""

import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import numpy as np
from PIL import Image

from sim.room import FIXED, look
from sim.tapo import FX, FY, SIZE, baseline, lighting, seeds, sensor_image


def credentials(file: Path) -> dict[str, str]:
    result = {}
    if file.exists():
        for line in file.read_text().splitlines():
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and key in ("TAPO_USER", "TAPO_PASS"):
                result[key] = shlex.split(value, comments=True)[0] if value else ""
    return result


def generate(sensors: Path, root: Path, port: int, synthetic: bool = False) -> list[dict]:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700, follow_symlinks=False)
    auth = {} if synthetic else credentials(Path.home() / ".config/hexapod/tapo.env")
    streams = {}
    cameras = json.loads(sensors.read_text())
    for i, camera in enumerate(cameras):
        host = camera.get("host")
        if host and not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", host):
            raise ValueError("Invalid camera host")
        camera["simulated"] = not (host and auth.get("TAPO_USER") and auth.get("TAPO_PASS"))
        if camera["simulated"]:
            pose = np.array(camera.pop("pose", FIXED[i % 2]))
            # Only the synthetic source sees truth. The hub starts near the mount.
            mount = look(((3.05 if i % 2 == 0 else -3.05), 2.4, 2.45))
            camera["registration"] = {
                "baseline": "simulated",
                "resolution": list(SIZE),
                "intrinsics": [FX, FY, 319.5, 179.5],
                "candidates": [p.tolist() for p in seeds(np.array(mount))],
            }
            image = root / f"room{i}.png"
            Image.fromarray(lighting(sensor_image(baseline(), pose, scale=3))).save(image)
        for profile, stream, height, rate in [("sub", 2, 360, 10), ("main", 1, 1080, 30)]:
            key = f"cam{i}_{profile}"
            if camera["simulated"]:
                ff = Path.home() / ".cache/ffmpeg-static/ffmpeg"
                # Encode the static test source once. Repeated PNG decoding and
                # H.264 encoding would compete with the WebRTC sender and renderer.
                clip = root / f"room{i}-{profile}.mp4"
                subprocess.run(
                    [
                        str(ff),
                        "-loglevel",
                        "error",
                        "-y",
                        "-threads",
                        "1",
                        "-i",
                        str(image),
                        "-vf",
                        f"scale=-2:{height},loop=loop=-1:size=1:start=0,setpts=N/({rate}*TB)",
                        "-t",
                        "2",
                        "-r",
                        str(rate),
                        "-pix_fmt",
                        "yuv420p",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "2",
                        "-b:v",
                        "512k" if profile == "sub" else "4M",
                        "-preset",
                        "veryfast",
                        "-tune",
                        "zerolatency",
                        "-g",
                        str(rate),
                        str(clip),
                    ],
                    check=True,
                )
                streams[key] = (
                    f"exec:{ff} -hide_banner -loglevel error -stream_loop -1 -re -i {clip} "
                    "-c:v copy -rtsp_transport tcp -f rtsp {output}"
                )
            else:
                user, password = (quote(auth[k], safe="") for k in ("TAPO_USER", "TAPO_PASS"))
                streams[key] = f"rtsp://{user}:{password}@{host}/stream{stream}"
            camera[profile] = f"rtsp://127.0.0.1:{port}/{key}"
    config = {
        "api": {"listen": ""},
        "webrtc": {"listen": ""},
        "rtsp": {"listen": f"127.0.0.1:{port}"},
        "streams": streams,
    }
    # Never truncate an old, possibly shared file or follow a stale link.
    with NamedTemporaryFile(dir=root, mode="w", delete=False) as output:
        temporary = Path(output.name)
        try:
            os.fchmod(output.fileno(), 0o600)
            json.dump(config, output)
            output.flush()
            temporary.replace(root / "go2rtc.json")
        finally:
            temporary.unlink(missing_ok=True)
    (root / "cameras.json").write_text(json.dumps(cameras))
    return cameras
