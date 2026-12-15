---
name: scan-to-scene
description: Refine a Hex capture's textured GLB in headless Blender, render its reserved ARKit views, and compare successive edits with the original stills using PSNR and LPIPS.
---

# Refine a scan

Use the uncompressed `model.glb` from the mesh step and the matching private
`holdout/` directory from normalize. The compressed web LODs require decoders
outside Blender's standard importer. Keep the source and camera files immutable.
The frame is metric Y-up. Blender's glTF importer converts it to Z-up and
`render.py` applies the same rotation to each camera. Keep the origin, scale,
sensor dimensions, row-major transforms, principal points and pixel aspect.

Run from the repository root in the mesh image or an environment with Blender
4.2, Python 3.12, NumPy, Pillow, PyTorch, torchvision and lpips 0.1.4. The image
caches the AlexNet weights. On HWGeekom wrap the command in `heavy` and keep
GPU work on Modal. Use a fresh output directory for each experiment.

```sh
python tools/scan-to-scene/refine.py model.glb holdout trial --iterations 4
```

1. Inspect `trial/step-00/` against the JPEGs listed in `holdout/cameras.json`,
   in order. Each PNG has the original resolution. Check registration before
   attributing a silhouette mismatch to missing geometry.
2. Inspect the proposed edits in `render.py`. The defaults split disconnected
   components, fill short boundary loops, impose a roughness floor and vary
   illumination from an area-weighted key and diffuse fill. Preserve intentional
   openings. For targeted changes, adjust `repair` or `light` in a working copy
   and rerun from the original GLB. Avoid deriving texture from evaluation photos.
3. Read `iterations.jsonl` for per-view and mean scores. Each candidate starts
   from the same mesh. Accept a higher PSNR or lower LPIPS only when the other
   metric does not regress. Stop at the first tie or regression, or at the cap.
   Compare the worst view visually. Report that repeated tuning uses the held-out
   set as validation.
4. Return the `scene.blend` and `scene.glb` under the directory named in
   `best.txt`, the score log and the changes that helped. Preserve rejected
   attempts for diagnosis. Keep scans, photos and renders private.
