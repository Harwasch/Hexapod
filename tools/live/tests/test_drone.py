import base64
import json
import struct

import cv2
import numpy as np

from sim.drone import picture


def test_simulated_wire_and_depth() -> None:
    for i in (0, 5, 15):
        frame = picture("sensor", i, 0, i * 1000)
        assert frame["body"][:3] == frame["camera"][:3]
        assert len(json.dumps(frame, allow_nan=False)) <= 180_000
        patch = base64.b64decode(frame["previewBase64"], validate=True)
        tag, w, h = struct.unpack_from("<4sHH", patch)
        assert tag == b"T2KF" and (w, h) == (80, 60)
        assert np.count_nonzero(np.frombuffer(patch, "<u2", w * h, 24)) > 0
        jpeg = np.frombuffer(patch, np.uint8, offset=24 + 2 * w * h)
        image = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
        assert image is not None and image.shape == (540, 960, 3)


def test_two_batteries_preserve_video_and_camera_order(tmp_path) -> None:
    import tarfile
    from datetime import UTC, datetime

    import av
    import pytest

    from drone_files import Clip, Picture, bundle, describe, times

    clips = []
    answers = []
    for leg in (0, 1):
        path = tmp_path / f"{leg}.mov"
        with av.open(str(path), "w") as movie:
            stream = movie.add_stream("mjpeg", rate=25)
            codec = stream.codec_context
            codec.width, codec.height, codec.pix_fmt = 96, 64, "yuvj420p"
            codec.thread_count = 1
            for n in range(5):
                image = np.full((64, 96, 3), leg * 100 + n * 10, np.uint8)
                frame = av.VideoFrame.from_ndarray(image, format="rgb24")
                movie.mux(stream.encode(frame))
            movie.mux(stream.encode())
        log = [
            Picture(500000 + i * 40000, (leg, i, 0, 0, 0, 0, 1), (0.7, 1.05, 0.5, 0.5))
            for i in range(5)
        ]
        clip = Clip(path, leg, log, [(0, 0), (2, 2), (4, 4)])
        report = describe(clip)
        assert report["ptsUs"] == [40000 * i for i in range(5)]
        clips.append(clip)
        answers.append({"sha256": report["sha256"], "logIndices": list(range(5))})
    dest = tmp_path / "scan.hexcap"
    started = datetime.now(UTC)
    bundle(dest, clips, answers, started, "Simulated")
    with tarfile.open(dest) as stored:
        metadata = stored.extractfile("manifest.json")
        frames = stored.extractfile("frames.jsonl")
        rgb = stored.extractfile("rgb.mov")
        assert metadata and frames and rgb
        manifest = json.load(metadata)
        assert manifest["frameCount"] == 10
        assert manifest["depthFrameCount"] == manifest["smoothedDepthFrameCount"] == 0
        rows = [json.loads(row) for row in frames]
        assert [row["transform"][3] for row in rows] == [0] * 5 + [1] * 5
        assert [row["timestamp"] for row in rows] == [i / 25 for i in range(10)]
        movie_file = tmp_path / "rgb.mov"
        movie_file.write_bytes(rgb.read())
        assert len(times(movie_file)) == 10
        with av.open(str(movie_file)) as video:
            assert [
                round(f.to_ndarray(format="rgb24").mean() / 10) for f in video.decode(video=0)
            ] == [0, 1, 2, 3, 4, 10, 11, 12, 13, 14]
    with pytest.raises(ValueError, match="changed"):
        bundle(dest, clips, answers[::-1], started, "Simulated")


def test_factory_and_property_are_measured_and_fit_the_preview_budget() -> None:
    for site in ("factory", "property"):
        for i in (0, 8, 17):
            frame = picture("sensor", i, 0, i * 1000, site)
            assert len(json.dumps(frame, allow_nan=False)) <= 180_000
            raw = base64.b64decode(frame["previewBase64"], validate=True)
            mm = np.frombuffer(raw, "<u2", 80 * 60, 24)
            assert np.count_nonzero((mm >= 150) & (mm <= 10000)) > 500


def test_site_areas_cover_three_scales() -> None:
    import pytest

    from sim.drone_sites import outlines

    for site, m2 in (("studio", 39.2), ("property", 8093.6), ("factory", 7260)):
        areas = outlines(site)
        assert set(areas) == {"scan", "mayFly", "avoid", "done", "found"}
        assert len({a["id"] for a in areas.values()}) == 5
        (x, z), _, (x2, z2), _ = areas["mayFly"]["outline"]
        assert (x2 - x) * (z2 - z) == pytest.approx(m2)
        assert areas["found"]["source"] == "found"


def test_door_preview_sees_beyond_the_limit_without_crossing() -> None:
    from sim.drone_sites import outlines
    from sim.drone_sites import scene as layout

    areas = outlines("door")
    edge = min(z for x, z in areas["mayFly"]["outline"])
    assert min(z for x, z in areas["found"]["outline"]) < edge
    for sequence in range(31):
        _, eye, _ = layout("door", sequence)
        assert eye[2] > edge
    row = picture("sensor", 6, 0, 12345, "door")
    data = base64.b64decode(row["previewBase64"], validate=True)
    assert len(json.dumps(row, allow_nan=False)) < 180_000
    depths = np.frombuffer(data, "<u2", 80 * 60, 24).reshape(60, 80)
    assert depths[30, 40] > 5000
    assert 2800 < depths[30, 22] < 4100
