"""Scan-like outdoor terrain: rolling ground, a 20 deg ramp, a 6 cm curb, 1 cm noise, holes."""
import numpy as np

rng = np.random.default_rng(7)
S, H = 16.0, 0.08  # size m, grid spacing m
n = int(S / H) + 1
xs = np.linspace(-S / 2, S / 2, n)
X, Y = np.meshgrid(xs, xs, indexing="xy")
Z = 0.25 * np.sin(X * 0.4) * np.cos(Y * 0.35) + 0.08 * np.sin(X * 1.7 + 1) * np.sin(Y * 1.3)
# ramp: 20 deg up from x=1..3 on band |y|<1.5, then plateau
ramp = np.clip((X - 1.0), 0, 2.0) * np.tan(np.radians(20))
Z += np.where(np.abs(Y + 3) < 1.5, ramp, 0)
# curb: 12 cm step at y = 3
Z += np.where(Y > 3.0, 0.06, 0.0)
Z += rng.normal(0, 0.01, Z.shape)  # scan noise
idx = np.arange(n * n).reshape(n, n)
a, b, c, d = idx[:-1, :-1], idx[:-1, 1:], idx[1:, :-1], idx[1:, 1:]
F = np.concatenate([np.stack([a, b, d], -1).reshape(-1, 3), np.stack([a, d, c], -1).reshape(-1, 3)])
V = np.stack([X.ravel(), Y.ravel(), Z.ravel()], -1)
# holes: 25 random patches of ~30-60 cm with triangles missing (shiny/dark/occluded spots)
cent = V[F].mean(1)
keep = np.ones(len(F), bool)
for _ in range(25):
    p = rng.uniform(-6, 6, 2)
    r = rng.uniform(0.15, 0.3)
    keep &= np.hypot(*(cent[:, :2] - p).T) > r
F = F[keep]
np.savez("terrain.npz", V=V.astype(np.float32), F=F.astype(np.int32))
print("verts", len(V), "tris", len(F), "holes removed", (~keep).sum())
