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
        # Licences: IBFS (the default max-flow solver) is research-only and TRWS is
        # Microsoft Research non-commercial. Use Boost's Boykov-Kolmogorov max-flow
        # (same minimum cut) and fail the build if either is switched on.
        "sed -i 's|^#define DELAUNAY_MAXFLOW_IBFS|// &|' /mvs/libs/MVS/SceneReconstruct.cpp && "
        "! grep -Eq '^[[:space:]]*#define[[:space:]]+DELAUNAY_MAXFLOW_IBFS' /mvs/libs/MVS/SceneReconstruct.cpp && "
        "grep -Eq '^[[:space:]]*#define[[:space:]]+TEXOPT_INFERENCE[[:space:]]+TEXOPT_INFERENCE_LBP' /mvs/libs/MVS/SceneTexture.cpp && "
        # OpenMVS 2.3.0 SceneTexture.cpp already integrates gradient magnitude over
        # visible pixels and multiplies by squared cosine per face. Apply the cached
        # focus prior in that same data term, before the seam optimizer.
        "sed -i '1i#include <fstream>' /mvs/libs/MVS/SceneTexture.cpp && "
        "sed -i '/adjust face quality with camera angle/a float viewWeight = 1.f; "
        'std::ifstream prior(std::string(imageData.name.c_str()) + ".weight"); '
        "if (prior) prior >> viewWeight;' /mvs/libs/MVS/SceneTexture.cpp && "
        r"sed -i 's/quality \*= SQUARE(cosFaceCam);/quality *= viewWeight * SQUARE(cosFaceCam);/' "
        "/mvs/libs/MVS/SceneTexture.cpp && "
        "grep -Fq 'viewWeight * SQUARE' /mvs/libs/MVS/SceneTexture.cpp && "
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
