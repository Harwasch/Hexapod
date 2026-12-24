import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.places import unpack
from register.automatic import locate, reference
from register.solve import errors
from sim.room import FIXED
from sim.tapo import baseline, burst, scan_frames, sensor_image


def test_no_pose_hint_and_pan():
    cv2.setNumThreads(1)
    scene = baseline()
    refs = []
    for frame in scan_frames(scene):
        ref = reference(unpack({"pose": frame.pose, "evidenceRefs": ["phone"]}, frame.patch()))
        if ref:
            refs.append(ref)
    rng = np.random.default_rng(2)
    for fixed in FIXED:
        pose = np.array(fixed)
        prior = None
        for angle in (0, 9):
            pose[3:] = (
                Rotation.from_rotvec([0, np.deg2rad(angle), 0]) * Rotation.from_quat(fixed[3:])
            ).as_quat()
            image = burst(sensor_image(scene, pose), rng, distort=False)[0]
            result = locate(refs, image, prior)
            assert result["quality"] > 0 and result["registration"] == "registered"
            cm, deg = errors(np.array(result["pose"]), pose)
            print(f"position={cm:.3f}cm orientation={deg:.3f}deg quality={result['quality']:.3f}")
            assert cm < 2 and deg < 0.5
            if angle:
                assert result["method"].endswith("/drift")
            prior = result
    lost = locate(refs, np.zeros_like(image), prior)
    assert lost["registration"] == "lost" and lost["quality"] == 0
    assert locate([], image)["registration"] == "lost"
