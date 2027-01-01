"""Jail-only sparse XFeat comparison. NumPy forward pass to fit the disk cap.

Architecture and checkpoint from VeRLab accelerated_features e92685f57f83.
Only the fixed checkpoint is accepted. No downloaded Python is executed.
"""

import collections
import hashlib
import io
import pickle
import sys
import zipfile
from pathlib import Path

if not sys.flags.isolated or Path.cwd() != Path("/out"):
    raise SystemExit("jail only")
sys.path.insert(0, "/out/lib")
import numpy as np


def tensor(data, offset, shape, stride, *_):
    assert offset == 0
    return data.reshape(shape)


class State(pickle.Unpickler):
    def find_class(self, module, name):
        return {
            ("collections", "OrderedDict"): collections.OrderedDict,
            ("torch._utils", "_rebuild_tensor_v2"): tensor,
            ("torch", "FloatStorage"): "<f4",
            ("torch", "LongStorage"): "<i8",
        }[module, name]

    def persistent_load(self, ref):
        kind, dtype, key, _, n = ref
        assert kind == "storage"
        return np.frombuffer(archive.read("archive/data/" + key), dtype, n)


blob = Path("xfeat.pt").read_bytes()
assert (
    hashlib.sha256(blob).hexdigest()
    == "0f5187fd7bedd26c7fe6acc9685444493a165a35ecc087b33c2db3627f3ea10b"
)
with zipfile.ZipFile(io.BytesIO(blob)) as archive:
    weights = State(io.BytesIO(archive.read("archive/data.pkl"))).load()


def block(x, name, stride=1):
    for i in range(4):
        p = f"{name}.{i}."
        if p + "weight" in weights:
            return x @ weights[p + "weight"][:, :, 0, 0].T + weights[p + "bias"]
        p += "layer."
        if p + "0.weight" not in weights:
            break
        w = weights[p + "0.weight"]
        if name == "block1":
            stride = 1 + i % 2
        if w.shape[-1] == 3:
            padded = np.pad(x, ((1, 1), (1, 1), (0, 0)))
            windows = np.lib.stride_tricks.sliding_window_view(
                padded, (3, 3), axis=(0, 1)
            )
            patches = windows[::stride, ::stride]
            x = patches.reshape(*patches.shape[:2], -1)
        stride = 1
        x = x @ w.reshape(len(w), -1).T
        x -= weights[p + "1.running_mean"]
        x /= np.sqrt(weights[p + "1.running_var"] + 1e-5)
        np.maximum(x, 0, out=x)
    return x


def resize(x, h, w):
    for axis, n in enumerate((h, w)):
        size = x.shape[axis]
        if size == n:
            continue
        u = ((np.arange(n, dtype=np.float32) + 0.5) * (size / n) - 0.5).clip(
            0, size - 1
        )
        i = u.astype(int)
        t = (u - i).astype("f").reshape((-1, 1, 1) if axis == 0 else (1, -1, 1))
        x = (1 - t) * x.take(i, axis) + t * x.take(np.minimum(i + 1, size - 1), axis)
    return x


def normal(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12)


def sample(m, u, v, cubic):
    def coeff(x):
        x = abs(x)
        if not cubic:
            return np.maximum(1 - x, 0)
        return np.where(
            x <= 1, 1 - 2.25 * x * x + 1.25 * x**3, -0.75 * (x - 1) * (x - 2) ** 2
        )

    r = range(-1, 3) if cubic else range(2)
    result = np.zeros((len(u), m.shape[2]), "f")
    for dy in r:
        for dx in r:
            x, y = np.floor(u).astype(int) + dx, np.floor(v).astype(int) + dy
            ok = (x >= 0) & (x < m.shape[1]) & (y >= 0) & (y < m.shape[0])
            result[ok] += m[y[ok], x[ok]] * (coeff(u - x) * coeff(v - y))[ok, None]
    return result


def extract(image):
    h, w = (a // 32 * 32 for a in image.shape)
    x = resize(image[..., None].astype("f") / 255, h, w)
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-5)
    small = x.reshape(h // 4, 4, w // 4, 4, 1).mean((1, 3))
    skip = small * weights["skip1.1.weight"][:, 0, 0, 0] + weights["skip1.1.bias"]
    # First block downsamples on its second and fourth layers.
    first = block(x, "block1")
    b = block(first + skip, "block2")
    c = block(b, "block3", 2)
    d = block(c, "block4", 2)
    e = block(d, "block5", 2)
    f = block(c + resize(d, h // 8, w // 8) + resize(e, h // 8, w // 8), "block_fusion")
    reliability = 1 / (1 + np.exp(-block(f, "heatmap_head")))
    patches = (
        x.reshape(h // 8, 8, w // 8, 8)
        .transpose(0, 2, 1, 3)
        .reshape(h // 8, w // 8, 64)
    )
    logits = block(patches, "keypoint_head")
    a = np.exp(logits - logits.max(2, keepdims=True))
    prob = (
        (a / a.sum(2, keepdims=True))[:, :, :64]
        .reshape(h // 8, w // 8, 8, 8)
        .transpose(0, 2, 1, 3)
        .reshape(h, w)
    )
    peaks = np.lib.stride_tricks.sliding_window_view(np.pad(prob, 2), (5, 5)).max(
        (2, 3)
    )
    j, i = np.where((peaks == prob) & (prob > 0.05))
    u, v = i / (w - 1) * (w // 8) - 0.5, j / (h - 1) * (h // 8) - 0.5
    score = prob[j, i] * sample(reliability, u, v, False).ravel()
    keep = np.argsort(-score)[:384]
    features = normal(sample(normal(f), u[keep], v[keep], True))
    return np.column_stack(
        (i[keep] * image.shape[1] / w, j[keep] * image.shape[0] / h, features)
    ).astype("<f4")


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as src, open(sys.argv[2], "wb") as dst:
        while header := src.read(8):
            h, w = np.frombuffer(header, "<i4").tolist()
            im = np.frombuffer(src.read(h * w), "u1").reshape(h, w)
            a = extract(im)
            dst.write(len(a).to_bytes(4, "little"))
            dst.write(a.tobytes())
