# Physics engine bench (Dec 27 2026)

Throwaway evidence for the engine pick, kept so results can be rerun. Synthetic, scan-like meshes only: no real
scan is ever committed here.

- `terrain.py`: 16 m yard with a 20° ramp, a 6 cm curb, 1 cm noise and holes -> `terrain.npz`.
- `mj_bench.py`: MuJoCo 4.2, rover on the yard as a whole mesh (fails: convex hull), heightfield, and 25 cm patches.
- `room.py`: room shell as surface tiles, table as one hull vs CoACD parts, a crate and a wall.
- `rp_bench.mjs`: Rapier 0.21 trimesh on the same yard. `mjw.mjs`: the same MuJoCo models in the official WASM build.

Results: https://claude.ai/artifact/DS5LqyBXvVMoqQZ7MXP4h8
