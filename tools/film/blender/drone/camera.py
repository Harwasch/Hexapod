"""cam_drone_wide and cam_drone_tall: a close-medium camera on the lift-off.

Locked off where the dock is at lift-off, in its heading frame, looking at a point between the
pad and the drone and focused on the drone while it is near. Same sensor convention as
scene.py's cameras (vertical fit, 24 mm), so a lens here means what it means there.
"""

from __future__ import annotations

import math

import bpy
import numpy as np
from mathutils import Vector

SENSOR_MM = 24.0
# Dock heading frame: x forward, y left, z up (metres from the pad centre). Close (1.75 m),
# behind the robot and a little to its right, on the low sun's side so the canopy and robot
# are front-lit. 0.45 m over the pad, just above deck height and looking slightly down, so a
# drone 0.3 m up is seen over the robot's arms against the hillside grass. From the side (or
# from higher up) the deck is seen from above while the drone is seen level, and the drone
# reads as hovering metres behind the robot even though it is over the pad. (At 16 degrees of
# sun the drone's shadow falls ~1 m ahead of the robot, in the grass, not on the solar top.)
OFFSET = (-1.7, -0.3, 0.45)
AIM = (0.1, 0.0, 0.2)
FOV = {"wide": 30.0, "tall": 48.0}  # vertical degrees
FSTOP = 8.0  # keeps both the robot and the drone sharp this close


def build(
    scene, frames, dock_pos, dock_rot, drone_pos, ref: int, offset=OFFSET, aim=AIM
) -> dict:
    # Locked off on a tripod where the dock is at lift-off: the robot stands through it, and a
    # camera that followed the body's sway through the pull read as shake.
    R = np.asarray(dock_rot[ref])
    yaw = math.atan2(R[1, 0], R[0, 0])
    c, s = math.cos(yaw), math.sin(yaw)
    heading = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    pos = Vector(np.asarray(dock_pos[ref]) + heading @ np.asarray(offset))
    look = Vector(np.asarray(dock_pos[ref]) + heading @ np.asarray(aim))
    cams = {}
    for crop in ("wide", "tall"):
        data = bpy.data.cameras.new(f"cam_drone_{crop}")
        data.sensor_fit = "VERTICAL"
        data.sensor_height = SENSOR_MM
        data.lens = SENSOR_MM / (2 * math.tan(math.radians(FOV[crop]) / 2))
        data.clip_start = 0.05
        data.clip_end = 20000.0
        data.dof.use_dof = True
        data.dof.aperture_fstop = FSTOP
        ob = bpy.data.objects.new(f"cam_drone_{crop}", data)
        scene.collection.objects.link(ob)
        ob.rotation_mode = "QUATERNION"
        ob.location = pos
        ob.rotation_quaternion = (look - pos).to_track_quat("-Z", "Y")
        for i, f in enumerate(frames):
            # Focus on the drone while it is near; on the aim point once it has gone.
            target = Vector(drone_pos[i])
            if (target - look).length > 2.0:
                target = look
            data.dof.focus_distance = (target - pos).length
            data.dof.keyframe_insert("focus_distance", frame=int(f))
        for anim in (data.animation_data,):
            for fc in anim.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
        cams[crop] = ob
    return cams
