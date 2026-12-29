import numpy as np

from buildup.geometry import Frame
from protocol import Packet
from vision.bench import Sink
from vision.surface import samples
from vision.tsdf import integrate, mesh_vertices
from vision.worker import envelope


class Volume:
    def __init__(self) -> None:
        self.frames: list[tuple] = []
        self.calls = 0

    def integrate(self, pose, k, depth, weight=1.0):
        if depth.shape[1] < 64:
            raise ValueError("expected 64x48..256x192 uint16 depth")
        self.frames.append((pose, k, depth, weight))

    def dirty(self, limit):
        self.calls += 1
        if self.calls > 2:
            return []
        return [((self.calls, 0, 0), np.eye(4, 3) * self.calls, np.array([[0, 1, 2]]))]


async def test_tsdf_uses_raw_envelopes_before_photo_selection() -> None:
    sink = Sink()
    sink.collect_depth = True
    d = Packet("depth", 123, indices=(1250,) * 4800, width=80, height=60)
    p = Packet("pose", 123, (0, 0, 0, 0, 0, 0, 1))
    for packet in (d, p):
        await sink.publish_data(envelope("bench", packet), topic="geometry.v1")
    assert not sink.frames
    assert sink.depths[123].shape == (60, 80)
    assert sink.depths[123].dtype == np.uint16
    assert (sink.depths[123] == 1250).all()


def test_integration_pairs_only_same_timestamp_and_weight() -> None:
    v = Volume()
    d = np.full((60, 80), 1000, np.uint16)
    k = np.array([0.7, 1.2, 0.5, 0.5])
    count, turned = integrate(v, {12: np.eye(4), 15: np.eye(4)}, {12: d, 14: d}, k)
    assert (count, turned) == (1, 0)
    assert len(v.frames) == 1
    pose, lens, depth, weight = v.frames[0]
    assert weight == 0.3 and np.array_equal(lens, k) and np.array_equal(depth, d)
    assert np.array_equal(pose, [0, 0, 0, 0, 0, 0, 1])


def test_portrait_adapter_preserves_every_world_point() -> None:
    v = Volume()
    d = np.arange(4800, dtype=np.uint16).reshape(80, 60) + 500
    k = np.array([1.2, 0.7, 0.51, 0.48])
    pose = np.eye(4)
    pose[:3, 3] = [1, 2, 3]
    count, turned = integrate(v, {1: pose}, {1: d}, k)
    assert (count, turned) == (1, 1)
    p, lens, rotated, _ = v.frames[0]
    assert rotated.shape == (60, 80)
    original = Frame("s", 1, np.array([1, 2, 3, 0, 0, 0, 1]), k, d, np.empty(0))
    adapted = Frame("s", 1, np.array(p), lens, rotated, np.empty(0))
    assert np.allclose(
        np.rot90(samples(original, False).reshape(80, 60, 3), -1),
        samples(adapted, False).reshape(60, 80, 3),
    )


def test_surface_drains_all_batches_and_ignores_unused_vertices() -> None:
    v = Volume()
    xyz = mesh_vertices(v)
    assert v.calls == 3
    assert np.array_equal(xyz, np.vstack([np.eye(3), np.eye(3) * 2]))


def test_colors_follow_vertex_height() -> None:
    from vision.surface import height_colors

    xyz = np.array([[0.0, -2.0, 0.0], [0.0, 0.0, 0.0], [0.0, 2.0, 0.0]])
    colors = height_colors(xyz, xyz)
    assert colors.shape == (3, 3)
    assert len(np.unique(colors, axis=0)) == 3
