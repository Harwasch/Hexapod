"""A look-dev stage for the robot alone: sky, sun, ground, cameras, low-sample renders.

Only the robot's tests use this; the film's real world comes from tools/film/blender/world.
"""

from __future__ import annotations

import math
import os

import bpy
import numpy as np
from mathutils import Vector


def reset() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def render_settings(scene, width=854, height=480, samples=24, threads=6) -> None:
    scene.render.engine = "CYCLES"
    c = scene.cycles
    c.device = "CPU"
    c.samples = samples
    c.use_adaptive_sampling = True
    c.adaptive_threshold = 0.02
    c.use_denoising = True
    c.denoiser = "OPENIMAGEDENOISE"
    c.max_bounces = 6
    c.diffuse_bounces = 3
    c.glossy_bounces = 3
    c.transparent_max_bounces = 4
    c.seed = 7
    scene.render.threads_mode = "FIXED"
    scene.render.threads = threads
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.render.fps = 24


def sky(scene, sun_elev_deg: float, sun_az_deg: float, strength: float = 1.0,
        sun_strength: float = 4.0, warm: float = 0.0) -> bpy.types.Object:
    """Nishita sky plus a matching sun lamp (azimuth from +x toward +y)."""
    world = bpy.data.worlds.new("RH_lookdev_world")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes["Background"]
    tex = nt.nodes.new("ShaderNodeTexSky")
    tex.sky_type = "NISHITA"
    tex.sun_disc = False
    tex.sun_elevation = math.radians(sun_elev_deg)
    tex.sun_rotation = math.radians(90 - sun_az_deg)
    tex.air_density = 1.4
    tex.dust_density = 2.5
    nt.links.new(tex.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = strength
    light = bpy.data.lights.new("RH_sun", "SUN")
    light.energy = sun_strength
    light.angle = math.radians(0.8)
    e = math.radians(sun_elev_deg)
    col = (1.0, 0.93 - 0.25 * warm, 0.84 - 0.42 * warm)
    light.color = col
    sun = bpy.data.objects.new("RH_sun", light)
    scene.collection.objects.link(sun)
    a = math.radians(sun_az_deg)
    to_sun = Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)))
    sun.rotation_euler = (-to_sun).to_track_quat("-Z", "Y").to_euler()
    return sun


def ground(scene, size: float = 30.0, height=None, res: int = 0,
           center=(0.0, 0.0)) -> bpy.types.Object:
    """A dry-grass coloured ground. With `height(x, y)` and `res` > 0 it is a displaced
    grid matching the terrain the feet are solved against."""
    if height is None or res <= 0:
        bpy.ops.mesh.primitive_plane_add(size=size)
        obj = bpy.context.active_object
    else:
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=res, y_subdivisions=res, size=size)
        obj = bpy.context.active_object
        cx, cy = center
        for v in obj.data.vertices:
            v.co.x += cx
            v.co.y += cy
            v.co.z = height(v.co.x, v.co.y)
        obj.data.update()
        for p in obj.data.polygons:
            p.use_smooth = True
    obj.name = "RH_lookdev_ground"
    obj.data.materials.append(straw_material())
    return obj


def straw_material() -> bpy.types.Material:
    """Dry summer ground: fine straw thatch over dusty soil, in soft patches."""
    mat = bpy.data.materials.get("RH_lookdev_straw")
    if mat:
        return mat
    mat = bpy.data.materials.new("RH_lookdev_straw")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    coord = nt.nodes.new("ShaderNodeTexCoord")
    streak = nt.nodes.new("ShaderNodeMapping")
    streak.inputs["Scale"].default_value = (30.0, 34.0, 30.0)
    nt.links.new(coord.outputs["Object"], streak.inputs["Vector"])
    fib = nt.nodes.new("ShaderNodeTexNoise")
    fib.inputs["Scale"].default_value = 4.0
    fib.inputs["Detail"].default_value = 10.0
    nt.links.new(streak.outputs["Vector"], fib.inputs["Vector"])
    patch = nt.nodes.new("ShaderNodeTexNoise")
    patch.inputs["Scale"].default_value = 0.6
    patch.inputs["Detail"].default_value = 4.0
    nt.links.new(coord.outputs["Object"], patch.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.07, 0.05, 0.026, 1)
    ramp.color_ramp.elements[1].color = (0.36, 0.26, 0.11, 1)
    ramp.color_ramp.elements[0].position = 0.35
    ramp.color_ramp.elements[1].position = 0.7
    mixf = nt.nodes.new("ShaderNodeMath")
    mixf.operation = "MULTIPLY"
    nt.links.new(fib.outputs["Fac"], mixf.inputs[0])
    soil = nt.nodes.new("ShaderNodeMapRange")
    soil.inputs["To Min"].default_value = 0.75
    soil.inputs["To Max"].default_value = 1.25
    nt.links.new(patch.outputs["Fac"], soil.inputs["Value"])
    nt.links.new(soil.outputs["Result"], mixf.inputs[1])
    nt.links.new(mixf.outputs["Value"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.9
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.5
    bump.inputs["Distance"].default_value = 0.003
    nt.links.new(fib.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def camera(scene, name: str, loc, target, lens: float = 50.0) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new(name)
    cam_data.lens = lens
    cam_data.sensor_width = 36.0
    cam_data.clip_start = 0.05
    cam = bpy.data.objects.new(name, cam_data)
    scene.collection.objects.link(cam)
    cam.location = loc
    d = Vector(target) - Vector(loc)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return cam


def render_still(scene, cam, path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    scene.camera = cam
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return path


def contact_sheet(paths: list[str], cols: int, out: str, pad: int = 4) -> str:
    """Tile rendered PNGs into one sheet (numpy; Blender ships no PIL)."""
    imgs = []
    for p in paths:
        im = bpy.data.images.load(p, check_existing=False)
        w, h = im.size
        a = np.array(im.pixels[:], dtype=np.float32).reshape(h, w, 4)
        imgs.append(a)
        bpy.data.images.remove(im)
    h, w = imgs[0].shape[:2]
    rows = (len(imgs) + cols - 1) // cols
    sheet = np.ones(((h + pad) * rows + pad, (w + pad) * cols + pad, 4), dtype=np.float32)
    sheet[..., :3] = 0.08
    for k, a in enumerate(imgs):
        r, c = divmod(k, cols)
        # Blender image rows run bottom-up: row 0 of the sheet is the bottom.
        y0 = (rows - 1 - r) * (h + pad) + pad
        x0 = c * (w + pad) + pad
        sheet[y0 : y0 + h, x0 : x0 + w] = a
    H, W = sheet.shape[:2]
    img = bpy.data.images.new("RH_sheet", W, H, alpha=False)
    img.pixels = sheet.ravel()
    img.filepath_raw = out
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return out


def encode_mp4(frames: list[str], out: str, fps: int = 24) -> str:
    """Join rendered PNGs into an H.264 review clip with Blender's own FFmpeg."""
    scene = bpy.data.scenes.new("RH_encode")
    im = bpy.data.images.load(frames[0])
    scene.render.resolution_x, scene.render.resolution_y = im.size
    bpy.data.images.remove(im)
    scene.render.resolution_percentage = 100
    scene.render.fps = fps
    scene.view_settings.view_transform = "Standard"
    se = scene.sequence_editor_create()
    strip = se.sequences.new_image("frames", frames[0], channel=1, frame_start=1)
    for p in frames[1:]:
        strip.elements.append(os.path.basename(p))
    scene.frame_start, scene.frame_end = 1, len(frames)
    r = scene.render
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format = "MPEG4"
    r.ffmpeg.codec = "H264"
    r.ffmpeg.constant_rate_factor = "HIGH"
    r.filepath = out
    bpy.ops.render.render(animation=True, scene=scene.name)
    bpy.data.scenes.remove(scene)
    return out
