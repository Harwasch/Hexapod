"""Single-frame HEVC loop, matching the pretend Neo 2. No timer or network."""

import contextlib
import os
import json
import sys
from fractions import Fraction
from pathlib import Path

import av
import numpy as np


def main(out, *, colour=False):
    encoder = av.CodecContext.create("libx265", "w")
    values = json.loads(os.environ.get("SORTIE_INPUTS", "{}")).get("values", {})
    encoder.width = int(values.get("width", 480))
    encoder.height = int(values.get("height", 270))
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, int(values.get("video_hz", 10)))
    rate = int(values.get("bitrate", 0))
    crf = int(values.get("crf", 21))
    mode = f"bitrate={max(1, rate // 1000)}" if rate else f"crf={crf}"
    encoder.options = {
        "preset": "ultrafast",
        "tune": "zerolatency",
        "x265-params": "keyint=1:repeat-headers=1:aud=1:pools=none:frame-threads=1:log-level=error:" + mode,
    }
    decoder = av.CodecContext.create("hevc", "r")
    decoder.thread_count = 1
    sink = Path(os.devnull) if out == Path("-") else out / "decoded.gray"
    path = os.getenv("SORTIE_ARCHIVE")
    with (
        sink.open("wb" if out == Path("-") else "xb") as frames,
        open(path, "xb") if path else contextlib.nullcontext() as archive,
    ):
        n = 0
        while data := sys.stdin.buffer.read(480 * 270 * 3):
            rgb = np.frombuffer(data, np.uint8).reshape(270, 480, 3)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            if (encoder.width, encoder.height) != (480, 270):
                frame = frame.reformat(width=encoder.width, height=encoder.height)
            frame.pts = n
            n += 1
            (packet,) = encoder.encode(frame)
            if archive:
                archive.write(bytes(packet))
            sys.stdout.buffer.write(packet.size.to_bytes(4, "little"))
            try:
                (image,) = decoder.decode(packet)
                if image.is_corrupt or (image.width, image.height) != (encoder.width, encoder.height):
                    raise ValueError("damaged picture")
                if (image.width, image.height) != (480, 270):
                    image = image.reformat(width=480, height=270)
                plane = image.to_ndarray(format="gray").tobytes()
            except (ValueError, av.error.FFmpegError):
                frames.write(bytes(480 * 270))
                sys.stdout.buffer.write(b"\0")
            else:
                frames.write(plane)
                sys.stdout.buffer.write(b"\1" + plane)
                if colour:
                    sys.stdout.buffer.write(image.to_ndarray(format="rgb24").tobytes())
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main(Path(sys.argv[1]), colour="--ground-rgb" in sys.argv[2:])
