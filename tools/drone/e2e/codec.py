"""Single-frame HEVC loop, matching the pretend Neo 2. No timer or network."""

import contextlib
import os
import sys
from fractions import Fraction
from pathlib import Path

import av
import numpy as np


def main(out, *, colour=False):
    encoder = av.CodecContext.create("libx265", "w")
    encoder.width, encoder.height = 480, 270
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 10)
    encoder.options = {
        "preset": "ultrafast",
        "tune": "zerolatency",
        "x265-params": "keyint=1:repeat-headers=1:aud=1:pools=none:frame-threads=1:log-level=error:crf=21",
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
            frame.pts = n
            n += 1
            (packet,) = encoder.encode(frame)
            if archive:
                archive.write(bytes(packet))
            sys.stdout.buffer.write(packet.size.to_bytes(4, "little"))
            try:
                (image,) = decoder.decode(packet)
                if image.is_corrupt or (image.width, image.height) != (480, 270):
                    raise ValueError("damaged picture")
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
