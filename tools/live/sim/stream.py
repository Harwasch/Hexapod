"""Continuous, inter-frame compressed observation stream, decoded at the hub."""

from fractions import Fraction

import av
import numpy as np


class Substream:
    def __init__(self, width: int, height: int):
        self.encoder = av.CodecContext.create("libx264", "w")
        self.decoder = av.CodecContext.create("h264", "r")
        self.encoder.thread_count = self.decoder.thread_count = 1
        self.encoder.width = width
        self.encoder.height = height
        self.encoder.pix_fmt = "yuv420p"
        self.encoder.time_base = Fraction(1, 15)
        self.encoder.bit_rate = 512000
        self.encoder.options = {
            "tune": "zerolatency",
            "preset": "veryfast",
            "maxrate": "512k",
            "bufsize": "512k",
        }
        self.gain = 1.0
        self.index = 0
        self.light = np.linspace(0.83, 1.04, width, dtype=np.float32)[None, :, None]

    def frame(self, rgb: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        self.gain += 0.2 * (np.clip(122 / max(1, float(rgb.mean())), 0.92, 1.12) - self.gain)
        noisy = rgb * self.light * self.gain + rng.standard_normal(rgb.shape, dtype=np.float32) * 4
        image = av.VideoFrame.from_ndarray(np.clip(noisy, 0, 255).astype(np.uint8), format="rgb24")
        image.pts = self.index
        self.index += 3
        (packet,) = self.encoder.encode(image)
        (decoded,) = self.decoder.decode(packet)
        return decoded.to_ndarray(format="rgb24")
