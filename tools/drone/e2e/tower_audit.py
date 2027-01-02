"""Untuned public JB3D Flight to Tower check using the 74e7bade8 aerial.py feed path."""

import os
from pathlib import Path

import cv2
import numpy as np

import picture_audit

SOURCE = Path.home() / ".cache/drone-scan/data/jb3d/Flight_to_tower"


def cadence(times):
    """Nearest exposure at 10 Hz, discarding intervals at least half a frame away."""
    targets = np.arange(times[0], times[-1] + 1e-6, .1)
    indices = np.abs(times[:, None] - targets).argmin(axis=0)
    return indices[np.abs(times[indices] - targets) < .05]


def read():
    with (SOURCE / "cameras.txt").open() as stream:
        camera = next(line.split() for line in stream if not line.startswith("#"))
    if camera[:4] != ["0", "RADIAL", "3840", "2160"]:
        raise ValueError("Unexpected JB3D calibration")
    f, cx, cy, k1, k2 = map(float, camera[4:])
    intrinsics = np.array([[f/8, 0, cx/8 - .5], [0, f/8, cy/8 - .5], [0, 0, 1]])
    grid = cv2.initUndistortRectifyMap(intrinsics, np.array([k1, k2, 0, 0]), None,
                                       intrinsics, (480, 270), cv2.CV_32FC1)
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "protocol_whitelist;file"
    video = cv2.VideoCapture(str(SOURCE / "video.MP4"), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1])
    times, images = [], []
    try:
        fps = video.get(cv2.CAP_PROP_FPS)
        if not 29 < fps < 31 or video.get(cv2.CAP_PROP_FRAME_COUNT) != 933:
            raise ValueError("Unexpected JB3D timing")
        for _ in range(933):
            if not video.grab():
                raise ValueError("Truncated video")
            t = video.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if int(np.floor(t*fps + .5)) < 172:
                continue
            ok, frame = video.retrieve()
            if not ok or frame.shape != (2160, 3840, 3):
                raise ValueError("Bad video frame")
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (480, 270), interpolation=cv2.INTER_AREA)
            images.append(cv2.remap(small, *grid, cv2.INTER_LINEAR))
            times.append(1 + t)
    finally:
        video.release()
    if len(times) != 761 or not np.all(np.diff(times) > 0):
        raise ValueError("Unexpected flight segment")
    return np.stack(images)[cadence(np.array(times))]


if __name__ == "__main__":
    cv2.setNumThreads(1)
    rows = list(picture_audit.measure(picture_audit.codec(read())))
    print("JB3D frames laplacian flat% contrast mean noise features matches retention%")
    print("Tower", *picture_audit.summary(rows))
    print("Matched / tested", sum(row[-2] for row in rows), sum(row[-1] for row in rows))
