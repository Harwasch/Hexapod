# Fixed camera placement evaluation

Run only offline in tools/live. The fixtures use original simulated boxes, patterns,
noise and overlays, plus J. Sturm, N. Engelhard, F. Endres, W. Burgard and D. Cremers,
A Benchmark for the Evaluation of RGB-D SLAM Systems, IROS 2012.
[TUM RGB-D](https://cvg.cit.tum.de/data/datasets/rgbd-dataset) is
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Extract [Freiburg 1 desk](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk.tgz)
(SHA-256 e983d6830916e66dc4a46a71368046b149b283de87769690e7aa4e0b9483530c)
under ~/.cache/tapo-bridge-tools/place-data/. The simulator crops, recolours,
overlays and compresses held-out RGB, pairs separate photos with nearest
registered depth and motion capture, and uses the recommended nominal ROS
intrinsics. The original sensor is a handheld Kinect. Motion and timing error
remain. These are real-image controls for matching, with narrower lenses and
lower viewpoints than the synthetic mounts.

Run heavy python -m sim.placement with argument desk, dev or held to build
the corresponding inputs there. Only public or generated photos, T2 data and
three analysis samples per query are cached. No private input or video is needed.
Use a separate process per experiment with at most four CPU cores, single-threaded
BLAS and a 4 GiB address space cap. Keep room seeds 4123 and 4854 for development.
Score all 31 reserved queries once per method. Position error above 2 cm OR
rotation error above 0.5 degrees makes any published pose wrong. Count all lost
results as abstentions, including the reverse views.

The rendered set covers missing combinations of high mounts, broad fields,
furniture changes and alternate lighting. Odd seeds see eight forward scan
views and even seeds only three with lower texture contrast. Other photos
primarily see side walls. Reverse scans face away from the feature wall with
a missing lower depth band. Simulated radial and tangential coefficients, IR
and rate targets are stress assumptions, not a measured camera calibration.
The foliage changes between visits. This does not model wind within a burst.
