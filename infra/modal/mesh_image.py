"""Build the photogrammetry toolchain remotely. Standalone smoke uses no GPU."""

import modal

app = modal.App("hex-scan-image-check")
base = (
    modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu24.04", add_python="3.12")
    .env(
        {
            "DEBIAN_FRONTEND": "noninteractive",
            "OMP_NUM_THREADS": "4",
            "OPENBLAS_NUM_THREADS": "4",
        }
    )
    .apt_install(
        "git",
        "curl",
        "unzip",
        "xz-utils",
        "build-essential",
        "cmake",
        "libpng-dev",
        "libjpeg-dev",
        "libtiff-dev",
        "libglu1-mesa-dev",
        "libglew-dev",
        "libglfw3-dev",
        "libboost-iostreams-dev",
        "libboost-program-options-dev",
        "libboost-system-dev",
        "libboost-serialization-dev",
        "libboost-thread-dev",
        "libopencv-dev",
        "libgmp-dev",
        "libmpfr-dev",
        "zlib1g-dev",
        "libeigen3-dev",
        "colmap",
        "libxrender1",
        "libxi6",
        "libxkbcommon0",
        "libxxf86vm1",
        "libxfixes3",
        "libsm6",
        "libegl1",
        "libgl1",
        "libxinerama1",
        "libxcursor1",
    )
    .run_commands(
        "git clone --depth 1 --branch v6.0.1 https://github.com/CGAL/cgal /cgal && "
        "cmake -S /cgal -B /cgal-build && cmake --install /cgal-build && rm -rf /cgal /cgal-build",
        "git clone https://github.com/cdcseacave/VCG /vcglib && git -C /vcglib checkout 658ba36d0a5666650da6e066b4794efc5a463407",
    )
    .run_commands(
        "git clone --depth 1 --branch v2.3.0 https://github.com/cdcseacave/openMVS /mvs && "
        # Backport the remaining-length fix for OpenMVS #1136. Ubuntu 24.04's
        # fortified snprintf aborts in the progress timer on multi-unit durations.
        "sed -i 's/_sntprintf(buf+len, 128,/_sntprintf(buf+len, sizeof(buf)-len,/g' /mvs/libs/Common/Util.h && "
        # v2.3 omits per-face texture indices for a single atlas. Mirror its
        # PLY writer's handling of that case in SaveOBJ.
        "sed -i 's/const auto texIdx = faceTexindices\\[idxFace\\];/const auto texIdx = faceTexindices.empty() ? 0 : faceTexindices[idxFace];/' /mvs/libs/MVS/Mesh.cpp && "
        "grep -q 'const auto texIdx = faceTexindices.empty()' /mvs/libs/MVS/Mesh.cpp && "
        # Exclude both restricted solvers. IBFS is for research only and the
        # Microsoft Research TRWS licence excludes commercial use. Require
        # Boost's Boykov-Kolmogorov max-flow (same minimum cut) and LBP.
        "sed -i 's|^#define DELAUNAY_MAXFLOW_IBFS|// &|' /mvs/libs/MVS/SceneReconstruct.cpp && "
        "! grep -Eq '^[[:space:]]*#define[[:space:]]+DELAUNAY_MAXFLOW_IBFS' /mvs/libs/MVS/SceneReconstruct.cpp && "
        "grep -Eq '^[[:space:]]*#define[[:space:]]+TEXOPT_INFERENCE[[:space:]]+TEXOPT_INFERENCE_LBP' /mvs/libs/MVS/SceneTexture.cpp && "
        "cmake -S /mvs -B /build -DCMAKE_BUILD_TYPE=Release -DOpenMVS_BUILD_VIEWER=OFF "
        "-DOpenMVS_MAX_CUDA_COMPATIBILITY=OFF -DOpenMVS_USE_PYTHON=OFF -DOpenMVS_USE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 "
        "-DVCG_ROOT=/vcglib -DCMAKE_LIBRARY_PATH=/usr/local/cuda/lib64/stubs && "
        "cmake --build /build -j 3 && cmake --install /build && "
        "ln -s /usr/local/bin/OpenMVS/* /usr/bin/ && rm -rf /build /vcglib /mvs",
    )
    .run_commands(
        "curl -fLsS --retry 3 https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz -o /b.tar.xz && "
        "mkdir /blender && tar -xJf /b.tar.xz -C /blender --strip-components=1 && "
        "rm /b.tar.xz && ln -s /blender/blender /usr/bin/blender && blender -v",
        "curl -fLsS --retry 3 https://github.com/zeux/meshoptimizer/releases/download/v1.3/gltfpack-ubuntu.zip -o /g.zip && "
        "echo '0666d9dc40d60fe5b9a45f3fc24f8e6ca87112974bd5de9ca57152aa13d06017  /g.zip' | sha256sum -c - && "
        "unzip -j /g.zip gltfpack -d /usr/local/bin && chmod +x /usr/local/bin/gltfpack && test -x /usr/local/bin/gltfpack",
    )
    .pip_install(
        "torch==2.8.0",
        "torchvision==0.23.0",
        "diffusers==0.35.2",
        "transformers==4.56.2",
        "accelerate==1.10.1",
        "lpips==0.1.4",
        "huggingface-hub==0.35.3",
    )
    .run_commands(
        "python -c \"from diffusers import MarigoldIntrinsicsPipeline; import lpips; lpips.LPIPS(net='alex')\"",
    )
)

#: Stands in for NVIDIA's driver library on a machine without a GPU. The OpenMVS programs are
#: linked against libcuda.so.1, which only a GPU container has, so without it none of them
#: starts. Every call answers CUDA_ERROR_NO_DEVICE (100), after which OpenMVS works on the CPU.
#: NVIDIA's own stub is no substitute: its cuGetErrorName leaves the name unset and OpenMVS
#: prints it.
NO_GPU_DIR = "/opt/no-gpu"
NO_GPU_SOURCE = (
    "nm -D --defined-only {stub} | awk '$2 == \"T\" && $3 ~ /^cu/ {{print $3}}' | cut -d@ -f1 | sort -u | "
    "awk '/^cuGetError(Name|String)$/ {{print \"int \" $1 \"(int e, const char **s) "
    "{{ *s = \\\"no GPU\\\"; return 0; }}\"; next}} "
    "{{print \"int \" $1 \"(void) {{ return 100; }}\"}}'"
)


def without_gpu(image: modal.Image) -> modal.Image:
    """`image` for a machine without a GPU. Never use it with one: it hides the real driver."""
    source = NO_GPU_SOURCE.format(stub="/usr/local/cuda/lib64/stubs/libcuda.so")
    library = f"{NO_GPU_DIR}/libcuda.so.1"
    return image.run_commands(
        f"mkdir -p {NO_GPU_DIR} && {source} > /tmp/no-gpu.c && grep -q 'int cuInit(' /tmp/no-gpu.c && "
        f"gcc -w -shared -fPIC -Wl,-soname,libcuda.so.1 -o {library} /tmp/no-gpu.c && rm /tmp/no-gpu.c && "
        "for tool in InterfaceCOLMAP DensifyPointCloud ReconstructMesh TextureMesh; do "
        f"LD_LIBRARY_PATH={NO_GPU_DIR} ldd /usr/bin/$tool > /tmp/needs && "
        "! grep 'not found' /tmp/needs || exit 1; done && rm /tmp/needs"
    ).env({"LD_LIBRARY_PATH": f"{NO_GPU_DIR}:/usr/local/cuda/lib64"})


@app.function(image=base, timeout=600, retries=0)
def check() -> None:
    import shutil

    for tool in (
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "ReconstructMesh",
        "RefineMesh",
        "TextureMesh",
        "blender",
        "gltfpack",
    ):
        if shutil.which(tool) is None:
            raise RuntimeError(tool)


# Only BASE is used here (Apache-2.0). Large and Giant bar commercial use. Never use them.
GUESS_REPO = "depth-anything/DA3-BASE"
GUESS_REVISION = "f4a6c9b3c95e41c82048423d3493a81ec3fa810e"
DA3_COMMIT = "3d835ec1a5802d64a8b8b15f817a1ab54809bfe4"
GUESS_PYTHON = "/opt/guess/bin/python"
GUESS_WEIGHTS = "/opt/guess/weights"


def with_guess(image: modal.Image) -> modal.Image:
    """Only the L4 runs the model. Its torch differs from the mesh tools' own."""
    return (
        image.pip_install("scipy==1.18.1", "open3d==0.19.0")
        .run_commands(
            "python -m venv /opt/guess",
            f"{GUESS_PYTHON} -m pip install torch==2.5.1 torchvision==0.20.1 xformers==0.0.28.post3 "
            f"git+https://github.com/ByteDance-Seed/Depth-Anything-3@{DA3_COMMIT} "
            "'huggingface_hub>=0.25' 'pillow>=10' 'numpy>=1.26' addict",
            f'{GUESS_PYTHON} -c "from huggingface_hub import snapshot_download; '
            f"snapshot_download('{GUESS_REPO}', revision='{GUESS_REVISION}', local_dir='{GUESS_WEIGHTS}')\"",
            f'HF_HUB_OFFLINE=1 {GUESS_PYTHON} -c "import torch, torchvision, xformers, addict; '
            "from depth_anything_3.api import DepthAnything3; "
            f"DepthAnything3.from_pretrained('{GUESS_WEIGHTS}')\"",
        )
        .env({"GUESS_PYTHON": GUESS_PYTHON, "GUESS_WEIGHTS": GUESS_WEIGHTS})
    )
