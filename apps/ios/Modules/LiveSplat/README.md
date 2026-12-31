# Scan preview (LiveSplat package)

## Camera overlay

The scan starts with an even grey veil. Once a surface has accumulated 250 ms of
usable views, the veil fades back to the camera over 250 ms. Short visits add up
throughout the recording. Only severe motion on Capture's smoothed blur meter shows
**Slow down**. The percentage counts 10 cm world cells that have earned a clear out
of all cells seen so far. Discovering more surfaces can lower the percentage.

- `ScanDepth` unprojects every second LiDAR pixel in each axis using the sensor
  intrinsics and ARKit pose. Medium and high confidence count. Neighbouring samples
  on the same surface give a tangent plane. Reprojection in the previous view estimates
  local smear during the exposure, including motion cancelled by following a subject.
  Both projections use the current frame's intrinsics. Samples in the outer 2% of
  each sensor edge count as seen but cannot contribute to dwell.
- `ScanCoverage` requires distance up to 4.5 m, incidence up to 80° and local smear
  below 4 image pixels in the same interior sample. Distant surfaces stay grey
  until viewed up close. Each cell gets at most one credit per depth frame.
  The first frame sets the clock. Subsequent frames contribute the interval since
  the preceding sampled frame, capped at 2/15 s (alternate frames at 15 Hz).
  A pause cannot supply a whole look or erase earlier credit. Cleared cells
  persist independently of mesh anchors, shutter decisions and preview geometry.
- Revealed colour carries a 15% cool wash until a second good view. The wash is
  mixed in display colour, so linear and plain targets look the same. The camera
  must move sideways relative to the first good ray by its squared range in metres
  divided by 48, bounded to 6–30 cm. Within 1.2 m, a 3 cm lean after a total
  second of good views also works. A step before colour appears skips the wash.
  Tint never affects the percentage or the saved coverage log.
- The serial worker samples at most 12 times per second. Colour changes publish
  immediately. Tint changes share the next publication or trigger one after
  250 ms, then fade for 250 ms. Each immutable 16-byte colour slot keeps its
  clear time and has one separate pending bit. Only active tint fades need a
  second table of times. Metal resolves both at live depth pixels and linearly
  upsamples the two channels with the same display transform as the camera.
- Shape mode still uses `MeshCoverage` for high-resolution JPEG admission and its
  private evidence log. The visual progress indicator measures looks at surfaces.
  It makes no prediction about final reconstruction quality.

## Optional live splat preview

Settings → **Live splat** enables Discs or Splat. Both share the same veil and return
to the live camera in cleared areas. Turning off **Coverage** shows the original fused
preview. Changing preview style can reset the geometry without resetting earned clears.
Simulated providers and replay remain labelled **Simulated**.

The App owns one ARSession and RealityKit ARView. Its serial delegate forwards
immutable frames to a one-frame mailbox. RealityKit's postprocess callback owns the
display loop and command queue. Texture wrappers and the ARFrame live through GPU
completion. No live GPU geometry is read back or exported.

- 262,144 surfels retain the exact 64-byte ABI (16 MiB). Four slots per bucket,
  nonblocking claims, capped running averages and bounded eviction keep memory flat.
- World cells are 2 cm below 3 m depth, 4 cm farther away. At most 12,288 rotating
  depth samples/keyframe and 10 keyframes/s. Discs admit high-confidence depth;
  Splat also admits medium confidence.
- Splat retains a fixed 16-byte normal/opacity per surfel, estimates normals from
  adjacent depth with an edge fallback, and sorts at most 32,768 evenly spaced
  slots with a bounded bitonic network. EWA quads use a 0.3-pixel filter and a
  96-pixel extent cap. It is a seeded preview, not a trained reconstruction.
- Three submissions above the existing 8 ms target reduce fusion from 10 to 5 to
  2.5 Hz, visible cells to every second/fourth slot, and internal longest edge from
  960 to 720 to 480 pixels. 120 inexpensive submissions recover a level. Low Power
  and thermal state impose a reversible floor. GPU timing, 60 fps and resident memory need a phone.

`SurfelReference.swift` and `GaussianSeed.swift` provide portable fusion/projection
references; `ingest(SplatFrame)` lazily allocates CPU hashes for offline fixtures
only. `FakeLiveSplat` supplies deterministic isolated UI coverage. See
[TESTING.md](TESTING.md) for commands and the evidence boundary.

## Saved trained splats (Build B)

`SavedSplat` reads the trainer's standard binary little-endian PLY, preserving
world position, quaternion covariance and opacity. The portable reader, orbit
math and far-to-near sorting have Linux tests. Saved display uses SH DC colour;
sharing retains the original PLY with all coefficients. No live preview geometry
is substituted for a trained result.

`SavedSplatRenderer` uses the same RealityKit postprocess ownership pattern as
`MetalPreview`: camera passthrough followed by premultiplied Gaussian quads into
the existing command buffer. It also draws into the result viewer's MTKView.
Camera matrices update from every live AR frame. Saved results and cloud scans
share a Metal radix pass that publishes a completed order asynchronously.
The cloud viewer stages visible chunks from a local octree. See the
[large scan checks](../../TESTING.md#large-saved-scans) for memory accounting,
cache invalidation and hardware targets. The App retains in-place eligibility through a pause
of the same session and invalidates it on interruption, dismantling or world reset. This conservatively hides the action rather than
pretending to relocalize a saved scan.

See [Build B implementation and acceptance](../../BUILD_B_REPORT.md) for device
validation, cloud handoff, storage, identifiers and compile self-audit.
