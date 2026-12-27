from collections import defaultdict

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from buildup.places import unpack
from register.markers import print_targets
from register.verify import combine, observe, report
from sim.markers import picture


def test_tape_free_report(tmp_path):
    pdf = tmp_path / "targets.pdf"
    print_targets(pdf)
    assert pdf.read_bytes().startswith(b"%PDF")
    sightings = defaultdict(list)
    for i in range(3):
        pose = np.r_[(i - 1) * 0.05, 0.02, 0.0, Rotation.from_euler("y", 0.04 * i).as_quat()]
        rgb, depth = picture(pose)
        phone = Frame("phone", i, pose, np.array([0.75, 720 / 540, 0.5, 0.5]), depth, rgb)
        observe(sightings, unpack({"pose": pose, "evidenceRefs": ["phone"]}, phone.patch()))
    targets = combine(sightings)
    assert len(targets) == 3
    cameras = []
    frames = {}
    for i in range(10):
        sid = str(i)
        truth = np.r_[0.08, -0.04, i * 0.02, Rotation.from_euler("x", 0.03).as_quat()]
        frames[sid] = cv2.cvtColor(picture(truth, 630)[0], cv2.COLOR_RGB2GRAY)
        if i == 9:
            truth[0] += 0.06
        cal = {
            "intrinsics": [420, 420, 319.5, 179.5],
            "resolution": [640, 360],
            "pose": truth.tolist(),
            "registration": "registered",
            "method": "Simulated",
        }
        cameras.append({"id": sid, "name": "Simulated " + sid, "calibration": cal})
    result = report(targets, cameras, frames)
    print(result)
    assert result["nineInTen"] and result["automatic"] == 9
    assert result["cameras"][9]["cm"] > 2
    del frames["0"]
    assert not report(targets, cameras, frames)["nineInTen"]
    assert not report(targets, cameras[1:5], frames)["nineInTen"]
    assert not report({}, cameras, frames)["passed"]
