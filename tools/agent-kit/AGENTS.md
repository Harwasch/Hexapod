# Model this place

The goal is an accurate, editable model of the scanned place. The judge uses unseen cameras.
Higher RGB PSNR, lower AlexNet LPIPS and lower mean absolute depth error in mm are better.
Missing surfaces cost 10,000 mm at valid depth pixels. A version needs a gain beyond noise
on at least one metric and no regression beyond noise on any metric.

`scene.json` is a JSON array of 1–64 objects in metres, +Y up. Each has a stable unique
`key` (1–64 letters, digits, underscores or hyphens), `name`, `stage` (shell, big, small or
movers) and one of the following.

- `parts` is an array of 1–100 boxes with `pose` [x,y,z,qx,qy,qz,qw], full positive
  `size` [x,y,z] and integer `color` (0xRRGGBB expressed in decimal).
- `mesh` is a relative file path. `meshFormat` defaults to `triangles-v1` (three little-endian
  float32 XYZ and uint8 RGBA vertices per triangle) or can be `photo-v1` (ATX1).
  Each file fits 1,000,000 bytes and all base64 together fit 4,194,304 bytes.

Optional hints are `class`, `movable`, `material` (wood, metal, fabric, soil, stone, glass,
plastic, other) and `hinge` (left, right, top). Unknown is null. Owner edits follow keys.

`worldops` uses WORLDOPS_URL and WORLDOPS_PLACE_KEY. Keep the key private.

- `pull` downloads scene.json and its meshes. If local work changed, the server model goes in
  training/current/ instead. `pull --replace` overwrites local edits. training/index.json lists
  poses, normalized fx fy cx cy, JPEGs, little-endian uint16 depth in mm (zero missing),
  photo patches and any GLB.
- `check` uses local OpenGL. Training photos and renders appear in training/checks. LPIPS is
  null without local Torch, LPIPS and cached AlexNet weights.
- `propose` validates and submits the whole model for a paid judgement.
- `feedback` returns worst regions and coarse error maps. `status` shows run state, cap and spend.
- `log "…"` records up to 160 characters for the owner. `save` uploads work under 200 MB
  excluding training, hidden files and links. It lists files skipped for containing the key.
  Keys without a run get `no_run` for `status` and `save`. A revoked run key returns `stop`.

Python helpers include `agent.scene_parts.Scene` and `agent.photo_patch.Patch`.
