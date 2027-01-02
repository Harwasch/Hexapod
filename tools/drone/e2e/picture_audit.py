"""Compare 480×270 simulated inputs with the fixed 74e7bade8 optics protocol."""

import argparse
import subprocess
from pathlib import Path

import cv2
import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe

SHAPE = (270, 480)


def codec(images):
    """Apply the same grayscale 1 Mbps H.264 feed as real/tum.py, once per clip."""
    def run(data, *args):
        return subprocess.run(
            [get_ffmpeg_exe(), "-loglevel", "error", "-threads", "1", *args, "pipe:1"],
            input=data, stdout=subprocess.PIPE, check=True,
        ).stdout

    stream = run(images.tobytes(), "-f", "rawvideo", "-pix_fmt", "gray", "-s", "480x270",
                 "-r", "10", "-i", "pipe:0", "-c:v", "libx264", "-preset", "veryfast",
                 "-tune", "zerolatency", "-threads", "1", "-b:v", "1000000", "-maxrate",
                 "1000000", "-bufsize", "500000", "-g", "20", "-pix_fmt", "yuv420p", "-f", "h264")
    data = run(stream, "-f", "h264", "-i", "pipe:0", "-threads", "1", "-pix_fmt", "gray",
               "-f", "rawvideo")
    return np.frombuffer(data, np.uint8).reshape(images.shape)


def measure(images):
    """Do not form matches across clip boundaries or average per-pair retention."""
    orb = cv2.ORB_create(nfeatures=800)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    previous = None
    kernel = np.outer([1, -2, 1], [1, -2, 1]).astype("f")
    for im in images:
        points, descriptors = orb.detectAndCompute(im, None)
        pairs = kept = 0
        if previous is not None and descriptors is not None and len(descriptors) >= 2:
            pairs = len(previous)
            kept = sum(a.distance < 0.75 * b.distance
                       for a, b in matcher.knnMatch(previous, descriptors, k=2))
        previous = descriptors
        blocks = im[:264].reshape(33, 8, 60, 8).std((1, 3))
        lap = cv2.Laplacian(im, cv2.CV_32F)
        noise = cv2.filter2D(im, cv2.CV_32F, kernel) / 6
        yield (lap.var(), 100 * (blocks < 5).mean(), im.std(), im.mean(),
               np.median(abs(noise)) / 0.67449, len(points), kept, pairs)


def summary(rows):
    a = np.array(rows)
    pairs = a[:, -1].sum()
    return [len(rows), *np.median(a[:, :-1], axis=0).round(3).tolist(),
            round(100 * a[:, -2].sum() / pairs, 3) if pairs else None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+", help="Raw 10 Hz luma files in time order")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    all_rows = []
    print("clip frames laplacian flat% contrast mean noise features matches retention%")
    for path in args.clips:
        frames = np.memmap(path, dtype=np.uint8, mode="r").reshape(-1, *SHAPE)
        rows = list(measure(codec(frames)))
        print(path.name, *summary(rows), flush=True)
        all_rows.extend(rows)
    print("pooled", *summary(all_rows))


if __name__ == "__main__":
    main()
