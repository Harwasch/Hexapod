"""A capability-scoped MCP server per model context. No scene credential crosses it."""

import asyncio
import base64
import json
import secrets
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

import cv2
import numpy as np
import uvicorn
from mcp.server.fastmcp import FastMCP, Image
from mcp.types import CallToolResult, ImageContent, TextContent

from agent.analysis_tools import check_motion, mesh, perceive, png, solve, splat, validate
from agent.evidence import Row, region
from agent.geometry import Frame
from agent.rendering import geometry, overlays, render
from agent.scene_parts import Scene
from agent.shell import extract
from agent.spatial import spatial
from agent.vision import jpeg
from agent.workspace import LIMIT, Blocked, Workspace, download
from protocol import Packet

Remote = Callable[[str, Row], Awaitable[Row]]


@dataclass
class Studio:
    work: Workspace
    place: str
    frames: dict[str, Frame]
    chunks: list[Packet]
    tracks: list[Row]
    physics: list[Row]
    library: Row
    hint: Callable[[str], Awaitable[None]]
    remote: Remote
    proposed: list[Row] | None = None
    source: str = ""
    schedule: int | None = None
    remaining: int = 40
    calls: list[str] = field(default_factory=list)

    def step(self, tool: str) -> None:
        if self.remaining <= 0:
            raise Blocked("turn cap")
        self.remaining -= 1
        self.calls.append(tool)


def server() -> FastMCP:
    return FastMCP(
        "scene",
        stateless_http=True,
        json_response=True,
        log_level="ERROR",
        streamable_http_path="/" + secrets.token_hex(24),
    )


def check_preview(view: str, image: np.ndarray, worst: list[Row]) -> CallToolResult:
    """Budget the serialized MCP result, including base64, metadata and framing."""
    h, w = image.shape[:2]
    info = TextContent(type="text", text=json.dumps({"view": view, "size": [w, h], "worst": worst}))
    longest = min(640, max(w, h))
    while longest:
        scale = longest / max(w, h)
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        preview = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        result = CallToolResult(
            content=[ImageContent(type="image", mimeType="image/jpeg", data=jpeg(preview)), info]
        )
        if len(result.model_dump_json().encode()) <= 24_000:
            return result
        longest = longest * 3 // 4
    raise ValueError("Check metadata too large")


def studio_tools(job: Studio) -> FastMCP:
    mcp = server()

    @mcp.tool()
    async def shell(command: str) -> str:
        """Full bash in /job. Python, git, node (three), blender -b -t 4. Each step commits.
        Write scene.json as an array of {key,name,stage:shell|big|small|movers,parts:[{pose:[x,y,z,qx,qy,qz,qw],size:[x,y,z],color:RGB_integer}]}.
        Give each object you separate its hints where the evidence shows them: class (chair,
        table, door, rock...), movable (true/false), material (wood|metal|fabric|soil|stone|
        glass|plastic|other) and, for a door, hinge (left|right|top). Omit what is unknown.
        Movable objects must not sink >1 cm into each other or the shell.
        Keep imported .atx textures via agent.scene_parts.Scene. For flat assets replace
        parts with "mesh":"item.tri". Convert GLB, USD or .blend with
        blender -b -t 4 --factory-startup --disable-autoexec --python-exit-code 1 -P /asset.py -- source.glb item.tri
        (target can also be .glb or .usda). Use flat materials, <=20833 triangles.
        Open code and assets live beside notes.md and tasks.json. Use fetch for packages."""
        job.step("shell")
        async with job.work.lock:
            output = await job.work.execute(command)
            await job.work.checkpoint()
            return output

    @mcp.tool()
    async def fetch(url: str, filename: str) -> int:
        """Fetch public HTTPS docs or a package to /job/filename. Use direct URLs."""
        job.step("fetch")
        raw = await download(url)
        async with job.work.lock:
            job.work.write(filename, raw)
            await job.work.checkpoint()
        return len(raw)

    def update(change: Callable[[Scene], Row]) -> Row:
        # Execute trusted helper code only. All job-supplied paths pass Workspace.read/write.
        scene = Scene(json.loads(job.work.read("scene.json")), job.work.read)
        result = change(scene)
        manifest = json.dumps(scene.rows).encode()
        if len(manifest) > LIMIT:
            raise ValueError("Scene manifest too large")
        checked = validate(scene.rows, scene.data)
        for row in scene.rows:
            if row.get("mesh") in scene.files:
                job.work.write(row["mesh"], scene.files[row["mesh"]])
        job.work.write("scene.json", manifest)
        return {
            **result,
            "objects": len(checked),
            "meshBase64Remaining": 4194304 - sum(len(o["meshBase64"] or "") for o in checked),
        }

    async def apply_edit(change: Callable[[Scene], Row]) -> Row:
        async with job.work.lock:
            result = await asyncio.to_thread(update, change)
            await job.work.checkpoint()
            return result

    @mcp.tool()
    async def import_scan(
        kind: str = "photo",
        key: str = "scan",
        refs: list[str] | None = None,
        bounds: list[float] | None = None,
    ) -> Row:
        """Append training photo meshes (optional frame refs), or kind=splat for colored fitted
        footprints. Optional bounds [xmin,ymin,zmin,xmax,ymax,zmax] select a local piece.
        Start with photo once. Large windows sample views to fit caps. Returns keys and sizes.
        Read /training/index.json for available views. In Python use from agent.scene_parts import
        Scene, s=Scene.load(), s.import_scan(kind,key,refs,bounds), s.save()."""
        job.step("import_scan")
        folder = job.work.training
        if folder is None:
            raise ValueError("Training catalog unavailable")
        return await apply_edit(lambda scene: scene.import_scan(kind, key, refs, bounds, folder))

    @mcp.tool()
    async def edit_scan(
        action: str,
        bounds: list[float],
        key: str = "part",
        source: str = "scan",
        stage: str = "shell",
        color: int | None = None,
        radius: int = 3,
    ) -> Row:
        """Edit the source key/group within [xmin,ymin,zmin,xmax,ymax,zmax] in world metres.
        cut separates textured triangles by centroid into key_0 etc. erase removes them.
        replace removes them and adds a clean box. extend just adds the box. Both require an
        RGB integer color and unique key. flatten snaps photo vertices to the midplane of the
        shortest box axis, retaining texture. fill repairs small photo depth holes within radius
        (1-16 pixels). Python: s.edit(action,bounds,key,source,stage,color,radius), s.save()."""
        job.step("edit_scan")
        return await apply_edit(
            lambda scene: scene.edit(action, bounds, key, source, stage, color, radius)
        )

    @mcp.tool()
    async def see(
        kind: str = "frames", ref: str = "", cell: str = "", since: str = "", index: int = 0
    ) -> Row:
        """Place-local frames (pose, pixel intrinsics, time), rgbd, lidar chunk by index,
        photo mesh, training splat, library. cell is a horizontal region. since is ISO time."""
        job.step("see")
        start = datetime.fromisoformat(since) if since else None
        frames = [
            f
            for f in job.frames.values()
            if (not cell or region(f) == cell)
            and (not start or (f.created_at and datetime.fromisoformat(f.created_at) >= start))
        ]
        if kind == "frames":
            return {
                "place": job.place,
                "frames": [
                    {
                        "ref": f.ref,
                        "pose": f.pose,
                        "k": f.k,
                        "region": region(f),
                        "at": f.created_at,
                        "simulated": f.simulated,
                    }
                    for f in frames
                ],
            }
        if kind == "lidar":
            chunks = []
            for packet in job.chunks:
                if start and packet.ms < start.timestamp() * 1000:
                    continue
                if cell:
                    cells = np.floor(np.array(packet.values).reshape(-1, 3)[:, [0, 2]] / 3)
                    if not np.any(np.all(cells == [int(x) for x in cell.split(",")], axis=1)):
                        continue
                chunks.append(packet)
            return {"count": len(chunks), "chunk": asdict(chunks[index]) if chunks else None}
        if kind == "library":
            return job.library
        if kind == "splat":
            return {"spz": base64.b64encode(await asyncio.to_thread(splat, frames)).decode()}
        f = job.frames[ref]
        if kind == "mesh":
            return mesh(f)
        if kind == "rgbd" and f.depth is not None:
            return {"jpeg": jpeg(f.image), "depthMm": png(f.depth)}
        raise ValueError("unknown observation")

    @mcp.tool()
    async def image(ref: str) -> Image:
        """Inspect an RGB observation at a training camera."""
        job.step("image")
        return Image(data=base64.b64decode(jpeg(job.frames[ref].image)), format="jpeg")

    @mcp.tool()
    async def perception(kind: str, ref: str, second: str = "", gpu: bool = False) -> Row:
        """segment, detect, match (second frame), depth or normals. Local detection is geometric."""
        job.step("perception")
        f, other = job.frames[ref], job.frames.get(second)
        if gpu:
            return await job.remote("perceive", {"kind": kind, "f": f, "other": other})
        return perceive(kind, f, other)

    @mcp.tool()
    async def build(kind: str = "planes", ref: str = "") -> Row:
        """Measured planes and unlabeled spatial clusters (planes), RGB-D image-to-3D (mesh) or Modal image3d."""
        job.step("build")
        if kind == "image3d":
            return await job.remote("image3d", {"f": job.frames[ref]})
        if kind == "mesh":
            return mesh(job.frames[ref])
        views = list(job.frames.values())
        surfaces = await asyncio.to_thread(extract, job.chunks, views)
        items = await asyncio.to_thread(spatial, job.chunks, surfaces, views)
        return {
            "planes": [{"name": s.name, "part": s.part.data()} for s in surfaces],
            "objects": [{"parts": [p.data() for p in cluster]} for cluster in items],
        }

    @mcp.tool()
    async def fit(kind: str, ref: str, observations: Row, gpu: bool = False) -> Row:
        """pose (xyz and pixels), material (pixels), light (pixels and normals), or differentiable (xyz, colors)."""
        job.step("fit")
        f = job.frames[ref]
        if gpu or kind == "differentiable":
            return await job.remote("fit", {"kind": kind, "f": f, "observations": observations})
        return solve(kind, f, observations)

    @mcp.tool(structured_output=False)
    async def check(
        ref: str, view: Literal["render", "depth", "edges"] = "render"
    ) -> CallToolResult:
        """Inspect one training camera as an inline JPEG. Choose render (default), depth error
        or edges. Worst depth regions use original image pixels in size [width,height]."""
        job.step("check")
        async with job.work.lock:
            objects = validate(json.loads(job.work.read("scene.json")), job.work.read)
        f = job.frames[ref]
        color, z = await asyncio.to_thread(render, geometry(objects), f)
        depth, edges, worst = overlays(f, color, z)
        image = {"render": color, "depth": depth, "edges": edges}[view]
        return check_preview(view, image, worst)

    @mcp.tool()
    async def dynamics(predictions: list[Row] | None = None) -> Row:
        """Observed movers and physics, or check script samples [{frame,xyz}] against live depth."""
        job.step("dynamics")
        if predictions is not None:
            return check_motion(predictions, job.frames)
        return {"tracks": job.tracks, "physics": job.physics}

    @mcp.tool()
    async def act(action: str, text: str = "", seconds: int = 0) -> str:
        """hint requests a phone view, schedule queues a revisit, note appends notes.md.
        propose freezes scene.json, code and assets for blind review."""
        job.step("act")
        async with job.work.lock:
            if action == "hint" and 0 < len(text) <= 240:
                await job.hint(text)
            elif action == "schedule" and 60 <= seconds <= 86400:
                job.schedule = seconds
            elif action == "note" and 0 < len(text) <= 4096:
                job.work.write("notes.md", job.work.read("notes.md") + text.encode() + b"\n")
                await job.work.checkpoint()
            elif action == "propose" and job.proposed is None:
                model = validate(json.loads(job.work.read("scene.json")), job.work.read)
                job.source = job.work.snapshot()
                job.proposed = model
            else:
                raise ValueError("invalid action or proposal already sealed")
        return "recorded"

    return mcp


def review_tools(worst: list[str]) -> tuple[FastMCP, set[int]]:
    mcp = server()
    seen: set[int] = set()

    @mcp.tool()
    async def compare(index: int) -> Image:
        """Inspect held photo | current version | candidate from left to right at one camera.
        Inspect every index before deciding."""
        if not 0 <= index < len(worst):
            raise ValueError("no such triptych")
        image = Image(data=base64.b64decode(worst[index], validate=True), format="jpeg")
        seen.add(index)
        return image

    return mcp, seen


@asynccontextmanager
async def endpoint(mcp: FastMCP) -> AsyncIterator[str]:
    """A private loopback capability. No logs of paths, prompts or tool payloads."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(
            mcp.streamable_http_app(),
            access_log=False,
            log_config=None,
            log_level="critical",
            ws="none",
            timeout_graceful_shutdown=2,
        )
        web = uvicorn.Server(config)
        task = asyncio.create_task(web.serve(sockets=[sock]))
        try:
            while not web.started:
                if task.done():
                    raise Blocked("MCP startup failed")
                await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{port}" + mcp.settings.streamable_http_path
        finally:
            web.should_exit = True
            await task
