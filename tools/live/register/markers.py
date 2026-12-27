"""Independent marker check. Never supply these correspondences to registration."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from register.solve import errors

CODES = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)


def print_targets(path: Path) -> None:
    # Six A4 sheets, 10 px per mm. Each black outer square is 180 mm wide.
    pages = []
    for index in range(6):
        page = Image.new("L", (2100, 2970), 255)
        marker = cv2.aruco.generateImageMarker(CODES, index, 1800)
        page.paste(Image.fromarray(marker), (150, 585))
        pages.append(page)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=254)


def reference(
    world: np.ndarray, image: np.ndarray, k: np.ndarray, dist: np.ndarray | None
) -> tuple[np.ndarray, float]:
    if len(world) < 12 or np.linalg.eigvalsh(np.cov(world.T))[0] < 0.0025:
        raise ValueError("Use at least three markers on different planes")
    ok, r, t = cv2.solvePnP(world, image, k, dist, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        raise ValueError("No survey solution")
    rot = cv2.Rodrigues(r)[0].T
    if np.any((world @ rot + t.ravel())[:, 2] <= 0):
        raise ValueError("Survey behind camera")
    pose = np.r_[-rot @ t.ravel(), Rotation.from_matrix(rot * [1, -1, -1]).as_quat()]
    pred = cv2.projectPoints(world, r, t, k, dist)[0].reshape(-1, 2)
    return pose, float(np.sqrt(np.mean(np.sum((pred - image) ** 2, axis=1))))


def detect(frame: np.ndarray) -> dict[str, np.ndarray]:
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    corners, ids, _ = cv2.aruco.ArucoDetector(CODES, params).detectMarkers(frame)
    if ids is None:
        return {}
    if len(set(ids.ravel())) != len(ids):
        raise ValueError("Duplicate marker ID")
    return {
        str(i): xy.reshape(4, 2).astype(float) for i, xy in zip(ids.ravel(), corners, strict=True)
    }


def compare(frame: np.ndarray, survey: dict, cal: dict) -> tuple[float, float, float]:
    if not cal or cal.get("registration") != "registered" or not cal.get("resolution"):
        raise ValueError("Need a registered camera and its lens")
    pairs = {i: xy for i, xy in detect(frame).items() if i in survey}
    if len(pairs) < 3:
        raise ValueError("Too few surveyed targets")
    xyz = np.array([survey[i] for i in pairs], float).reshape(-1, 3)
    pixels = np.array(list(pairs.values()), float).reshape(-1, 2)
    # Detect at native resolution, then undo the analysis resize (pixel centres).
    pixels = (pixels + 0.5) * np.array(cal["resolution"]) / frame.shape[1::-1] - 0.5
    fx, fy, cx, cy = cal["intrinsics"]
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], float)
    dist = np.array(cal["distortion"], float) if cal.get("distortion") else None
    truth, rms = reference(xyz, pixels, k, dist)
    return (*errors(np.array(cal["pose"]), truth), rms)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(required=True, dest="action")
    actions.add_parser("print").add_argument("pdf", type=Path)
    check = actions.add_parser("check")
    check.add_argument("survey", type=Path)
    check.add_argument("calibration", type=Path)
    check.add_argument("frames", nargs="+", type=Path)
    args = parser.parse_args()
    if args.action == "print":
        print_targets(args.pdf)
    else:
        survey = json.loads(args.survey.read_text())
        cal = json.loads(args.calibration.read_text())
        rows = []
        for path in args.frames:
            frame = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if frame is None:
                raise ValueError("Unreadable survey frame")
            rows.append(compare(frame, survey, cal))
        print("cm, deg, survey RMS px (p50 / p95)", np.percentile(rows, [50, 95], axis=0))
        if not np.all(np.array(rows)[:, :2] < [2, 0.5]):
            raise SystemExit("Pose gate missed")
