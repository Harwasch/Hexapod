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


def test_fixed_rig_day_and_ir():
    from sim.room import look
    from sim.tapo import camera_view

    scene = baseline()
    refs = [
        v
        for f in scan_frames(scene)
        if (v := reference(unpack({"pose": f.pose, "evidenceRefs": ["phone"]}, f.patch())))
    ]
    wins = 0
    for i, (f, d) in enumerate([(260, 0), (380, 0), (680, 0), (410, -0.13), (515, 0.08)]):
        for side in (-1, 1):
            truth = np.array(look((side * (2.9 - i * 0.55), 2.22, 2.42)))
            passed = True
            for night in [False, True]:
                image = camera_view(scene, truth, f, d, night)
                result = locate(refs, image)
                cm, deg = errors(np.array(result["pose"]), truth)
                passed &= result["registration"] == "registered" and cm <= 2 and deg <= 0.5
                print(
                    f"{f} k1={d} side={side} night={night} {cm:.3f}cm {deg:.3f}deg {result['inliers']} f={result['intrinsics'][0]:.1f} d={result.get('distortion', [0])[0]:.3f} reason={result['reason']}"
                )
            wins += passed
    print(f"{wins}/10 both lighting conditions")
    assert wins >= 9


async def test_mount_lifecycle():
    from unittest.mock import AsyncMock, MagicMock

    from change.__main__ import Receiver
    from link import ms
    from register import worker

    receiver = Receiver()
    place = receiver.placement
    writer = MagicMock(request=AsyncMock(return_value=[]), elements=AsyncMock(return_value=[]))
    roster = [{"kind": "browser", "id": "desk"}] + [
        {"id": s, "kind": s} for s in ("camera", "onvif", "rtsp", "tapo")
    ]

    def send(topic, data):
        packet = MagicMock(topic=topic, data=data)
        packet.participant.identity = "sensor:desk"
        receiver.data(packet)

    await place.tick(writer, roster)
    assert place.active == {"camera", "onvif", "rtsp", "tapo"}
    send("budget", b'{"fixed":true}')
    send("frame", b'{"ms":123,"k":[0.67,1.3,0.4,0.55]}')
    await place.tick(writer, roster)
    assert "desk" in place.active
    image = np.zeros((360, 640, 3), np.uint8)
    place.offer("desk", image, ms())
    await place.tick(writer, roster)
    url, lost = writer.request.call_args.args
    assert url.endswith("?expectedVersion=0")
    assert lost["reason"] and lost["quality"] == 0
    assert np.allclose(lost["intrinsics"], [428.8, 468, 255.5, 197.5])
    manual = dict(lost, version=1, registration="registered", method="manual", reason=None)
    roster[0]["calibration"] = manual
    for _ in range(2):
        place.offer("desk", image, ms())
        writer.request.reset_mock()
        await place.tick(writer, roster)
        writer.request.assert_not_called()
    send("frame", b'{"ms":124,"k":[0.9,1.6,0.5,0.5]}')
    place.offer("desk", image, ms())
    await place.tick(writer, roster)
    writer.request.assert_not_called()
    place.offer("desk", cv2.resize(image, (1280, 720)), ms())
    await place.tick(writer, roster)
    writer.request.assert_not_called()
    place.offer("desk", cv2.resize(image, (480, 640)), ms())
    await place.tick(writer, roster)
    writer.request.assert_not_called()
    send("budget", b'{"fixed":false}')
    await place.tick(writer, roster)
    assert "desk" not in place.active
    moved = writer.request.call_args.args[1]
    assert moved["registration"] == "drift" and moved["reason"] == "Camera moved"
    assert moved["pose"] == manual["pose"]
    send("budget", b'{"fixed":true}')
    await place.tick(writer, roster)
    place.offer("desk", image, ms())
    await place.tick(writer, roster)
    assert writer.request.call_args.args[0].endswith("?expectedVersion=1")
    place.leave("desk")
    assert "desk" not in place.active
    textured = np.random.default_rng(15).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    assert worker.moved(textured, np.roll(textured, 30, axis=1))
    assert not worker.moved(textured, textured)


def test_parked_portrait_browser_preserves_aspect_and_off_axis_lens():
    from sim.room import look

    scene = baseline()
    refs = [v for frame in scan_frames(scene) if (v := reference(frame))]
    truth = np.array(look((0.0, 2.25, 2.4)))
    truth[3:] = (
        Rotation.from_quat(truth[3:]) * Rotation.from_euler("z", 90, degrees=True)
    ).as_quat()
    k = np.array([[470.0, 0, 165.5], [0, 470.0, 327.5], [0, 0, 1.0]])
    image = scene.render(truth, k, (360, 640))[0]
    reported = np.array([470 / 360, 470 / 640, 166 / 360, 328 / 640])
    result = locate(refs, image, reported=reported)
    assert result["registration"] == "registered"
    assert result["resolution"] == [360, 640]
    cm, deg = errors(np.array(result["pose"]), truth)
    print(f"portrait {cm:.3f} cm {deg:.3f} deg")
    assert cm <= 2 and deg <= 0.5


def test_joint_refine_of_unknown_off_axis_lens():
    from sim.room import look
    from sim.tapo import camera_view

    scene = baseline()
    refs = [v for frame in scan_frames(scene) if (v := reference(frame))]
    truth = np.array(look((-1.15, 2.22, 2.42)))
    centre = (332.5, 170.5)
    image = camera_view(scene, truth, 439, -0.12, False, centre=centre, k2=0.035)
    result = locate(refs, image)
    cm, deg = errors(np.array(result["pose"]), truth)
    print(cm, deg, result["intrinsics"], result.get("distortion"))
    assert result["registration"] == "registered"
    assert np.linalg.norm(np.subtract(result["intrinsics"][2:], centre)) < 4
    assert abs(result["intrinsics"][0] - 439) < 5
    assert result["distortion"][0] < 0 < result["distortion"][1]
    assert cm <= 2 and deg <= 0.5


def test_temporal_fusion_denoises_and_isolates_fresh_mounts():
    from register.burst import Burst
    from register.worker import Placement

    burst = Burst()
    rng = np.random.default_rng(487)
    source = rng.integers(32, 224, (360, 640), np.uint8)
    for i in range(35):
        image = (source + rng.normal(0, 10, source.shape)).astype(np.uint8)
        burst.add(image, i * 100)
    denoised, count = burst.take(3500)
    assert count == 30 and cv2.absdiff(denoised, source).mean() < 3
    assert burst.take(3500) is None
    pan = np.roll(source, 5, axis=1)
    burst.add(pan, 3600)
    assert burst.take(3600)[1] == 1
    burst.add(source, 3500)  # reordered packet
    assert burst.take(3600) is None
    burst.add(pan, 3700)
    assert burst.take(8000) is None
    burst.add(pan, 8000)
    assert burst.take(8000)[1] == 1
    burst.add(255 - pan, 8100)
    assert burst.take(8100)[1] == 1

    place = Placement()
    place.active.add("a")
    place.lens("a", np.array([1, 1, 0.5, 0.5]))
    place.offer("a", image, 1)
    place.lens("a", np.array([2, 2, 0.5, 0.5]))
    assert "a" not in place.latest
    place.offer("a", image, 2)
    place.leave("a")
    assert "a" not in place.latest


async def test_full_window_refines_early_pose_only_once(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from link import ms
    from register import worker

    placed = {"registration": "registered", "reason": None, "method": "T2/SIFT/PnP-RANSAC/radial"}
    monkeypatch.setattr(worker, "locate", lambda *_: placed.copy())
    place = worker.Placement()
    roster = [{"kind": "rtsp", "id": "desk"}]
    writer = MagicMock(request=AsyncMock(return_value=[]), elements=AsyncMock(return_value=[]))
    await place.tick(writer, roster)
    image = np.zeros((360, 640, 3), np.uint8)
    start = ms() - 3000
    for i in range(31):
        place.offer("desk", image, start + i * 100)
        if i not in (0, 29, 30):
            continue
        writer.request.reset_mock()
        await place.tick(writer, roster)
        if i == 30:
            writer.request.assert_not_called()
        else:
            args = writer.request.call_args.args
            assert args[1]["method"].endswith("/fused") == (i == 29)
            roster[0]["calibration"] = dict(args[1], version=i + 1)


async def test_manual_movement_and_new_save():
    from unittest.mock import AsyncMock, MagicMock

    from link import ms
    from register.worker import Placement

    place = Placement()
    writer = MagicMock(request=AsyncMock(return_value=[]), elements=AsyncMock(return_value=[]))
    manual = {
        "version": 5,
        "method": "manual",
        "registration": "registered",
        "pose": [1, 2, 3, 0, 0, 0, 1],
        "quality": 0,
        "resolution": [1280, 720],
        "intrinsics": [800, 800, 639.5, 359.5],
    }
    roster = [{"kind": "camera", "id": "desk", "calibration": manual}]
    await place.tick(writer, roster)
    image = np.random.default_rng(15).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    shifted = np.roll(image, 30, axis=1)
    for i, frame in enumerate([image, cv2.resize(image, (1280, 720)), shifted, shifted, shifted]):
        writer.request.reset_mock()
        place.offer("desk", frame, ms() + i)
        await place.tick(writer, roster)
        if i == 2:
            url, notice = writer.request.call_args.args
            assert url.endswith("?expectedVersion=5")
            assert notice["registration"] == "drift"
            assert notice["pose"] == manual["pose"]
            manual.update(version=6, registration="drift")
        else:
            writer.request.assert_not_called()
        if i == 3:
            manual.update(version=7, registration="registered")
    assert place.manual["desk"][0] == 7
    writer.elements.assert_not_called()
