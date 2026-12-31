"""Build a fresh namespace for either route. Never fall back to host execution."""

import os
import sys
import sysconfig
from pathlib import Path

from .inputs import Session

TOOLS = Path(__file__).resolve().parent
BLENDER = Path.home() / ".local/opt/blender-4.2.23-linux-x64"
WEIGHTS = "hub/checkpoints/alexnet-owt-7be5be79.pth"
LIB = Path("/usr/lib/x86_64-linux-gnu")
MESA = Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json")


def intel_render_node() -> Path | None:
    for node in sorted(Path("/dev/dri").glob("renderD[0-9]*")):
        vendor = Path("/sys/class/drm") / node.name / "device/vendor"
        if (
            not node.is_symlink()
            and node.is_char_device()
            and os.access(node, os.R_OK | os.W_OK)
            and vendor.is_file()
            and vendor.read_text().strip() == "0x8086"
        ):
            return node
    return None


def command(
    job: Session, judge_socket: Path, argv: list[str], *, https_socket: Path | None = None
) -> list[str]:
    if not argv or job.route not in ("A", "C"):
        raise ValueError("missing command or invalid route")
    args = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    env = {
        "HOME": "/tmp",
        "USER": "builder",
        "LOGNAME": "builder",
        "PATH": "/tools/bin:/opt/python/bin:/opt/blender:/usr/bin:/bin",
        "PYTHONPATH": "/tools:/opt/packages",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TORCH_HOME": "/opt/weights",
        "ROOM_ROUTE": job.route,
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "LP_NUM_THREADS": "1",
        # glcontext's ctypes lookup needs /sbin/ldconfig, absent in this namespace.
        "GLCONTEXT_LINUX_LIBGL": str(LIB / "libGL.so.1"),
        "GLCONTEXT_LINUX_LIBEGL": str(LIB / "libEGL.so.1"),
        "__EGL_VENDOR_LIBRARY_FILENAMES": str(MESA),
        "LIBGL_DRIVERS_PATH": str(LIB / "dri"),
        "EGL_PLATFORM": "surfaceless",
    }

    def mount(src: Path, dst: str, *, writable: bool = False) -> None:
        if not src.exists() or src.is_symlink():
            raise ValueError(f"expected local mount: {src}")
        if src.resolve().is_relative_to(job.judge.resolve()) or job.judge.resolve().is_relative_to(
            src.resolve()
        ):
            raise ValueError("judge folder must stay private")
        args.extend(["--bind" if writable else "--ro-bind", str(src.resolve()), dst])

    # The dynamic loader and native Python/Blender dependencies share this
    # read-only runtime with GLVND, Mesa, libgallium and the DRI drivers.
    mount(LIB, str(LIB))
    mount(MESA, str(MESA))
    args.extend(["--symlink", "usr/lib", "/lib", "--symlink", "usr/bin", "/bin"])
    node = intel_render_node()
    if node is None:
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    else:
        # A regular --ro-bind adds nodev. Keep device access on this single
        # render node, then remount it read-only. No card nodes or host sysfs.
        args.extend(["--dev-bind", str(node), str(node), "--remount-ro", str(node)])
    for path in (
        "/usr/bin",
        "/lib64",
        "/etc/fonts",
        "/etc/ld.so.cache",
        "/etc/ssl/certs/ca-certificates.crt",
    ):
        if Path(path).exists():
            mount(Path(path).resolve(), path)
    mount(Path(sys.base_prefix).resolve(), "/opt/python")
    mount(Path(sysconfig.get_path("purelib")), "/opt/packages")
    mount(BLENDER, "/opt/blender")
    mount(Path.home() / ".cache/torch" / WEIGHTS, "/opt/weights/" + WEIGHTS)
    modules = ["__init__", "__main__", "model", "inputs", "scores"]
    tools = ["check", "propose"]
    if job.route == "C":
        modules.extend(["editing", "fit", "paint", "dynamics", "overlaps", "physics"])
        mount(TOOLS.parents[1] / "sim/worldops_sim/scene.py", "/tools/worldops_sim/scene.py")
        env["MUJOCO_GL"] = "disable"
        tools.extend(["fit", "paint", "overlaps", "physics"])
    for module in modules:
        mount(TOOLS / f"{module}.py", f"/tools/room_bench/{module}.py")
    for tool in tools:
        mount(TOOLS / "tool", f"/tools/bin/{tool}")
    mount(job.training, "/training")
    mount(job.work, "/room", writable=True)
    mount(judge_socket, "/run/judge.sock")
    if https_socket is not None:
        mount(https_socket, "/run/https.sock")
        mount(TOOLS / "bridge.py", "/tools/bridge.py")
        env["HTTPS_PROXY"] = env["https_proxy"] = "http://127.0.0.1:8080"
        argv = ["/opt/python/bin/python3", "/tools/bridge.py", *argv]
    for name, value in env.items():
        args.extend(["--setenv", name, value])
    return [*args, "--chdir", "/room", "--", *argv]
