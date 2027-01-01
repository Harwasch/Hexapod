# Limits of the camera map

Simulated evaluation only. A clear sweep proves clearance against the map.
The map cannot exclude a cord, a glass edge, or a leg that looks like the
wall and falls between samples. Growing the swept box cannot help when all
the overlapping voxels have the same false background evidence.

The flight map requires continuous coverage on the sampled range grid across
the projection of a whole cell. This assumes the surface between samples
does not hide a closer object. It also assumes the camera heading is within
the guard's 0.15 radian consistency tolerance. The telemetry comparison does
not certify that absolute error. Verify it independently for a physical rig.

The registered phone sweep supplies initial space independently of the
aircraft. Its dense zero-bound depth samples still use the central-ray test.
The mesh can add obstacles. Removing triangles from a replay still leaves
phone depth, which a phone without LiDAR may also lack. Do not infer an
equivalent opening scan from RGB alone.

Before flight the person must identify thin, transparent, reflective and
low-contrast hazards and keep their corridors outside the allowed area.
If the opening scan and exclusion marks cannot establish the launch,
return and landing corridors, refuse the mission. Operator marks must
take precedence over later optical clearance. This is a requirement for
the opening workflow, not an implemented hazard detector.
