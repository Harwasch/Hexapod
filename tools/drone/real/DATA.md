# Real replay source register

| Source and setting | Download terms verbatim | Commercial internal test | Size | Picture, cadence and shutter | Reference and limits |
| --- | --- | --- | --- | --- | --- |
| [TUM RGB-D](https://cvg.cit.tum.de/data/datasets/rgbd-dataset) handheld desk, office, industrial hall and low texture | “Creative Commons 4.0 Attribution License (CC BY 4.0)” | Yes, credit below | 5.034 GB selected tgz | 640×480 nominal 30 Hz, Kinect RGB rolling, Xtion shutter unverified | 100 Hz optical mocap + registered depth. [Calibration study](https://www.cvg.cit.tum.de/_media/spezial/bib/sturm12iros.pdf) estimates relative <1 mm, <0.5° at Kinect, depth noise ~1 cm to 2 m, ~5 cm at 4 m. No such guarantee for Xtion. |
| [EuRoC MAV](https://projects.asl.ethz.ch/datasets/euroc-mav/) drone in machine hall and Vicon rooms | [“In Copyright - Non-Commercial Use Permitted”](https://www.research-collection.ethz.ch/items/bcaf173e-5dac-484b-bc37-faf97a594f1f) | No, excluded | 11 flights | 752×480 stereo mono 20 Hz global | Leica prism position in hall, Vicon 6DoF and laser room scans in lab. Millimetre-class instruments, synchronization limited. |
| [ADVIO](https://github.com/AaltoVision/ADVIO) iPhone walking indoors and outside | “Creative Commons Attribution-NonCommercial 4.0 (CC BY-NC 4.0)” | No, excluded | 71–255 MB each | 1280×720 portrait 60 Hz, rolling assumed | Inertial path with manual fixes, no dense reference or guaranteed per-frame accuracy. |
| [NTU VIRAL](https://ntu-aris.github.io/ntu_viral_dataset/) UAV at buildings | [“CC BY-NC-SA 4.0”](https://huggingface.co/datasets/Yuan-Shenghai/NTU-VIRAL-DATASET) | No, excluded | 4–9.4 GB each | 752×480 stereo 10 Hz global | Leica prism position only (0.4 m lever arm), LiDAR, no absolute camera attitude bound. |
| [JB3D](https://zenodo.org/records/22787920) drone outdoors, festival grounds | “Creative Commons Attribution 4.0 International” | Yes with attribution | 84.9 GB, Flight to tower 334 MB, smallest scan 3.7 GB | 14 videos 30 Hz, verify dimensions per clip, shutter unknown | Reconstructed per-frame poses and five LiDAR scans. [Translation correction](https://github.com/JB3D-Dataset/Multi-View-Stereo/blob/main/Translation_correction/README.md) required, no certified pose error. |
| [GeoNadir FAIR](https://registry.opendata.aws/geonadir-fair-data/) agricultural UAV surveys | “Creative Commons Attribution 4.0 International license” | Yes with attribution | Survey dependent | Stills, variable resolution and shutter, no fixed rate | Orthomosaics and sometimes elevation models. No independent timed pose truth promised. |

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) permits commercial use. Keep attribution, licence and change notice with any shared derivatives. No footage distributed here.

TUM RGB-D Benchmark, J. Sturm, N. Engelhard, F. Endres, W. Burgard and D. Cremers,
“A Benchmark for the Evaluation of RGB-D SLAM Systems”, IROS 2012.
[Official sequences](https://webshare.cvg.cit.tum.de/g/rgbd/dataset/) and
[camera calibration](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats).
We resample and rectify images, transcode the feed and filter depth for scoring.

| Sequence | Archive MB | Test | Split |
| --- | ---: | --- | --- |
| freiburg1_xyz | 448 | slow office translation | fit |
| freiburg1_rpy | 410 | nominal pure rotation (some residual translation) | check |
| freiburg1_desk | 344 | fast desk sweeps | check |
| freiburg1_room | 782 | handheld whole office | fit |
| freiburg3_nostructure_notexture_far | 194 | Xtion over blank plane | fit |
| freiburg2_large_with_loop | 2854 | long industrial hall loop | check |
