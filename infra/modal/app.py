"""Pinned gsplat 1.6.0 source training image (512d366b), using the existing recipe.

The pipeline runs in Modal's Python 3.12; the trainer retains its isolated Python 3.10
venv. CUDA 12.8 devel supplies nvcc without a GPU at image-build time. Explicit CUDA_HOME,
TORCH_CUDA_ARCH_LIST and MAX_JOBS avoid device discovery and bound compilation. gsplat's
experimental inference extension is not used by simple_trainer and is not built.

The CPU build checks validate imports, argv and the existing trainer wrappers.
The image build, CUDA gradients, memory use and training quality still require the
production-path Modal smoke runs; source inspection and local stand-ins do not prove them.
No nvidia-ncore: only the optional NCore dataset path imports it; we use COLMAP.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import modal

#: Where `tools/pipeline` and `tools/captures` go inside the container. Siblings, because
#: `captures_bridge.py` finds the packer at `../captures` relative to itself; the pipeline
#: is imported by bare module name, so it goes on `sys.path` whole.
PIPELINE_DIR = "/opt/pipeline"
CAPTURES_DIR = "/opt/captures"

#: And where they are on the machine running `modal deploy`. Both are needed and they are
#: not interchangeable: the decorators below execute *locally* at deploy time and read
#: the tier table, while the function body executes in the container and reads the
#: copies. Absolute, so `modal deploy` works from any directory.
#:
#: This whole module is imported a second time, inside every container, before the
#: function can run -- and there it is `/root/app.py`, with no repository around it.
#: `parents[2]` of that path does not exist, and computing it unconditionally crashed
#: every container on import: the first real deploy crash-looped on `IndexError: 2`
#: while the client waited for a result that could never come. In the container the
#: pipeline is the image's own copy, so that is what the tier table is read from; the
#: local-file image steps below are only read when Modal builds the image.
HERE = Path(__file__).resolve().parent

# Next to this file locally, and at /root in every image built below.
sys.path.insert(0, str(HERE))
from gsplat_build import compile_gsplat  # noqa: E402

if modal.is_local():
    REPO_ROOT = HERE.parents[1]
    LOCAL_PIPELINE = REPO_ROOT / "tools" / "pipeline"
    LOCAL_CAPTURES = REPO_ROOT / "tools" / "captures"
else:
    LOCAL_PIPELINE = Path(PIPELINE_DIR)
    LOCAL_CAPTURES = Path(CAPTURES_DIR)

#: What the 3.12 side needs: the transfer, and every module `stages` imports -- which is
#: every stage, because `remote.execute` registers them all. Missing any one of these was
#: an `ImportError` before the first byte moved; the first version of this file installed
#: two of the six, and `tools/pipeline/tests/test_modal_image.py` now pins the list.
#: NumPy/Pillow match the tested pipeline uv.lock; Python 3.10 trainer pins stay separate.
IMAGE_PACKAGES: tuple[str, ...] = (
    "boto3==1.43.94",
    "numpy==2.5.3",
    "pillow==13.0.0",
    "pyyaml==6.0.3",
    "imageio-ffmpeg==0.6.0",
    "opencv-python-headless==4.10.0.84",
)

#: CUDA devel and torch agree at 12.8; retain the isolated Python 3.10 trainer venv.
CUDA_BASE = "nvidia/cuda:12.8.1-devel-ubuntu22.04"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
TORCH_PACKAGES: tuple[str, ...] = ("torch==2.9.1+cu128", "torchvision==0.24.1+cu128")
#: The library and examples come from exactly the same source commit.
GSPLAT_COMMIT = "512d366b67073d77ca099ede742683c165dfc23b"
GSPLAT_DIR = "/opt/gsplat"
GSPLAT_TRAINER = f"{GSPLAT_DIR}/examples/simple_trainer.py"
#: CUDA extension pinned by the upstream examples.
FUSED_SSIM = "git+https://github.com/rahul-goel/fused-ssim@a7c48d6dd7ac6dc39a7958c7c4452e0b10418f38"
#: A100, A10, L4/L40S all run sm_80. fused-ssim's setup.py adds sm_75/80/89 of its own when
#: it sees no GPU; this list is what torch's extension builder adds on top.
#: sm_80 runs on A100, A10, L4 and L40S by same-major compatibility, as the old wheel did. Each
#: extra architecture repeats gsplat's largest kernels: measured on 16 cores with sm_80 + sm_89,
#: one source took 68 minutes alone.
CUDA_ARCHS = "8.0"
TRAINER_VENV = "/opt/trainer"
TRAINER_PYTHON = f"{TRAINER_VENV}/bin/python"
_PIP = f"{TRAINER_VENV}/bin/pip"

#: Six hours. A training stage that has not finished by then is wrong rather than slow,
#: and `ModalAdapter`'s own default timeout is the same number for the same reason.
TIMEOUT_S = 6 * 3600

#: No Modal-side retries. `CloudRunner` owns retrying, because it is the thing that
#: knows about attempts, ledgers and moving a stage to another provider after too many
#: preemptions. A second retry policy underneath it would make the attempt count in
#: `attempts.json` a fiction.
RETRIES = 0

#: CPU and memory *reserved* for every GPU function (Modal's `cpu=` counts physical
#: cores, two vCPUs each). Without them a GPU container is reserved 0.125 of a core and
#: 128 MiB, and bursts into whatever its host's other tenants leave -- and the trainer is
#: CPU-fed: four DataLoader workers decode a JPEG per step, and the main process launches
#: every step's kernels from Python. Two block parts of one fan-out, the same code on the
#: same cameras, trained at 18 and 3 it/s on two fresh L4 containers (job 33bc1bff), and
#: the slow one's final checkpoint sync, which touches no GPU, took 65 s against 4.4 s.
#: `remoteHost` (tools/pipeline/host.py) now says which it was on the next run: the cores
#: a call got, the cgroup's throttling and pressure, the GPU's utilisation and clock.
#: Modal bills CPU and memory at max(reserved, used), so reserving them costs at most:
#: 2 x $0.0472 + 16 GiB x $0.0080 = $0.222 an hour when the trainer uses less, nothing
#: extra when it uses more (the L4 itself is $0.80). The limit stays soft: a quiet host
#: still lets the call burst above it. That reservation is priced into every GPU call's
#: `costUsd` (`modal_adapter.GPU_RESERVATION`, which `tests/test_modal_image.py` holds
#: to these two: change one and change the other).
GPU_CPU_CORES = 2.0
GPU_MEMORY_MIB = 16384

#: Thread pools sized to that reservation rather than to `os.cpu_count()`, which in a
#: container is the *host's* cores (dozens): OpenMP, MKL, OpenBLAS and OpenCV would
#: otherwise each start that many threads per process -- the trainer and each of its four
#: DataLoader workers -- and spin them against a two-core share.
THREAD_ENV: dict[str, str] = {
    "OMP_NUM_THREADS": "4",
    "MKL_NUM_THREADS": "4",
    "OPENBLAS_NUM_THREADS": "4",
    "OPENCV_FOR_THREADS_NUM": "4",
}

_IGNORE = ["tests", ".venv", ".tmp", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"]

image = (
    modal.Image.from_registry(CUDA_BASE, add_python="3.12")
    .apt_install(
        "git",
        "python3.10",
        "python3.10-venv",
        "python3.10-dev",
        "build-essential",
        # cv2 (opencv-python-headless) still links these.
        "libglib2.0-0",
        "libgl1",
    )
    .run_commands(
        f"python3.10 -m venv {TRAINER_VENV}",
        # setuptools and wheel too: fused-ssim is built with --no-build-isolation, so it
        # builds with whatever this venv has, and Ubuntu 22.04's bundled setuptools is
        # older than the one that can build a wheel without the `wheel` package.
        f"{_PIP} install pip==25.3 setuptools==80.9.0 wheel==0.45.1",
        f"{_PIP} install {' '.join(TORCH_PACKAGES)} --index-url {TORCH_INDEX}",
    )
    .add_local_file(
        HERE / "trainer-requirements.txt", "/opt/twin/trainer-requirements.txt", copy=True
    )
    .run_commands(
        # torch pinned by constraint as well as by being installed first: without it an
        # unpinned transitive requirement is free to "upgrade" torch to a CUDA build the
        # source extensions were not compiled against.
        f"printf '%s\\n' {' '.join(TORCH_PACKAGES)} > /opt/twin/constraints.txt",
        f"{_PIP} install -c /opt/twin/constraints.txt -r /opt/twin/trainer-requirements.txt",
        f"{_PIP} install -c /opt/twin/constraints.txt --no-build-isolation {FUSED_SSIM}",
        f"git init {GSPLAT_DIR} && git -C {GSPLAT_DIR} remote add origin https://github.com/nerfstudio-project/gsplat "
        f"&& git -C {GSPLAT_DIR} fetch --depth 1 origin {GSPLAT_COMMIT} "
        f"&& git -C {GSPLAT_DIR} checkout --detach FETCH_HEAD "
        f"&& git -C {GSPLAT_DIR} submodule update --init --recursive",
        env={"TORCH_CUDA_ARCH_LIST": CUDA_ARCHS, "CUDA_HOME": "/usr/local/cuda", "MAX_JOBS": "16"},
    )
    # Its own step, on its own cores: on Modal's default builder this compile did not finish
    # in over 2 hours; 16 cores run the small sources together, and the largest take most of it.
    .add_local_file(HERE / "gsplat_build.py", "/root/gsplat_build.py", copy=True)
    .run_function(
        compile_gsplat,
        args=(_PIP, GSPLAT_DIR, CUDA_ARCHS),
        cpu=(16, 16),
        memory=(48000, 48000),
        timeout=7200,
    )
    .run_commands(
        # The LPIPS network the trainer builds in its constructor downloads AlexNet's
        # weights on first use; fetched here so a run does not depend on that host.
        f"{TRAINER_PYTHON} -c 'from torchmetrics.image.lpip import "
        f'LearnedPerceptualImagePatchSimilarity as L; L(net_type="alex", normalize=True)\'',
        env={"TORCH_CUDA_ARCH_LIST": CUDA_ARCHS, "CUDA_HOME": "/usr/local/cuda"},
    )
    .pip_install(*IMAGE_PACKAGES)
    .env(
        {
            "GSPLAT_TRAINER": GSPLAT_TRAINER,
            "GSPLAT_PYTHON": TRAINER_PYTHON,
            "PYTHONUNBUFFERED": "1",
            **THREAD_ENV,
        }
    )
    .add_local_dir(LOCAL_CAPTURES, CAPTURES_DIR, ignore=_IGNORE, copy=True)
    .add_local_dir(LOCAL_PIPELINE, PIPELINE_DIR, ignore=_IGNORE, copy=True)
    .add_local_file(HERE / "check_trainer.py", "/opt/twin/check_trainer.py", copy=True)
    .run_commands(
        # Guarded full-state resume seam, only against the pinned trainer. No GPU.
        f"{TRAINER_PYTHON} {PIPELINE_DIR}/resume_trainer.py {GSPLAT_TRAINER}",
        # The last word before the image is accepted: does this trainer take this argv?
        f"{TRAINER_PYTHON} /opt/twin/check_trainer.py {GSPLAT_TRAINER} {PIPELINE_DIR}",
        # And does the held-out error pass import torch, gsplat and the trainer's own
        # dataset classes under that interpreter? (`train`'s `holdout_error`; no GPU used.)
        f"{TRAINER_PYTHON} {PIPELINE_DIR}/holdout_error.py --self-check --trainer {GSPLAT_TRAINER}",
        # And does the trainer still have the loop `converge_trainer.py` ends early (the
        # step lists re-read every step, `eval`, `cli(main, cfg)`), under that interpreter?
        f"{TRAINER_PYTHON} {PIPELINE_DIR}/converge_trainer.py --self-check "
        f"--trainer {GSPLAT_TRAINER}",
        # And does it still call the module-global `rasterization` that block training's
        # frozen ring patches (`block_trainer.py`, tools/pipeline/blocks.py)?
        f"{TRAINER_PYTHON} {PIPELINE_DIR}/block_trainer.py --self-check --trainer {GSPLAT_TRAINER}",
        # And does the 3.12 side import every stage (the list above, pinned by a test)?
        f"cd {PIPELINE_DIR} && python -c 'import remote, stages, captures_bridge'",
    )
)

#: COLMAP's vocabulary tree for sequential matching's loop detection, which is what lets
#: `pose` match a video's frames sequentially without leaving an orbit open (`sfm.py`).
#: The FLANN-format Flickr100K 32K-word tree: the one COLMAP 3.9.1 reads (3.11's
#: `vocab_tree_faiss_*` files are a format 3.9.1 cannot load). Pinned to the copy COLMAP
#: attaches to its 3.11.1 GitHub release; downloaded 2026-09-26, 15,229,678 bytes, and
#: byte-identical (same sha256) to the copy on the COLMAP site
#: (demuc.de/colmap/vocab_tree_flickr100K_words32K.bin) that the README's sequential +
#: loop timings were measured with.
VOCAB_TREE_URL = (
    "https://github.com/colmap/colmap/releases/download/3.11.1/vocab_tree_flickr100K_words32K.bin"
)
VOCAB_TREE_SHA256 = "d37d8f19ee0a49705c4c0b06967a08cedfed5cf86519eada3271497256732bc2"
VOCAB_TREE = "/opt/colmap/vocab_tree_flickr100K_words32K.bin"

#: The same Flickr100K 32K-word tree in the faiss format COLMAP 3.11+ reads, for
#: `colmap: "4.2"` (`colmap4.py`): 4.x cannot load the FLANN file above, and pycolmap's
#: wheel is built without the download its default tree (256K words) would need. The
#: same vocabulary size as 3.9.1's, so an A/B compares versions rather than trees. From
#: the same 3.11.1 release; downloaded 2026-09-28, 9,477,067 bytes.
VOCAB_TREE_FAISS_URL = (
    "https://github.com/colmap/colmap/releases/download/3.11.1/"
    "vocab_tree_faiss_flickr100K_words32K.bin"
)
VOCAB_TREE_FAISS_SHA256 = "921e894b7d81f5cf223df824a02b9932660cddf00a815c93fc7c0bd690fc639e"
VOCAB_TREE_FAISS = "/opt/colmap/vocab_tree_faiss_flickr100K_words32K.bin"

#: The pose stage's global mapper (`mapper: global`): GLOMAP as COLMAP 4 ships it, from
#: pycolmap's prebuilt manylinux wheel (CPython 3.10-3.14, glibc >= 2.28; this image is
#: 24.04, glibc 2.39) rather than a from-source COLMAP 4 build. About 135 MB unpacked, and
#: seconds to install. Extraction and matching stay on apt's 3.9.1 unless a run asks for
#: `colmap: "4.2"`, which runs all three steps on this wheel (`colmap4.py`);
#: `global_sfm.py` says why and what was measured. Pinned to the version
#: `global_sfm.PYCOLMAP_VERSION` names.
PYCOLMAP = "pycolmap==4.2.0"

#: COLMAP's threads on the CPU box: `cpu4`'s 4 physical cores (`modal_adapter.CPU_TIERS`),
#: two hardware threads each -- the reservation it is billed for. Without it COLMAP's -1
#: counts the *host's* cores, as the GPU image's `THREAD_ENV` explains for the trainer,
#: and starts a SIFT thread (an image's scale space each) per host core in 8 GiB.
#: `sfm.default_threads` reads it; `tests/test_modal_image.py` holds it to `CPU_TIERS`.
COLMAP_THREADS = "8"

#: The CPU box's image: what `pose` needs and nothing a GPU does. Ubuntu 24.04 because
#: its `colmap` package is 3.9.1, the version every pose measurement and test in this
#: repository was made with; the CUDA image above is 22.04, whose package is 3.7.
#: Offscreen Qt because COLMAP links Qt and there is no display. The vocabulary tree is
#: fetched at build time and checked against its sha256, so a changed or truncated file
#: fails the build rather than a capture's loop detection; `$COLMAP_VOCAB_TREE` is how
#: `sfm.vocab_tree_path` finds it.
cpu_image = (
    modal.Image.from_registry("ubuntu:24.04", add_python="3.12")
    # The remote app module imports this helper even when it serves a CPU stage.
    .add_local_file(HERE / "gsplat_build.py", "/root/gsplat_build.py", copy=True)
    .apt_install("colmap", "curl", "ca-certificates")
    .run_commands(
        f"mkdir -p {Path(VOCAB_TREE).parent}",
        f"curl -fsSL --retry 3 -o {VOCAB_TREE} {VOCAB_TREE_URL}",
        f"echo '{VOCAB_TREE_SHA256}  {VOCAB_TREE}' | sha256sum -c -",
        f"curl -fsSL --retry 3 -o {VOCAB_TREE_FAISS} {VOCAB_TREE_FAISS_URL}",
        f"echo '{VOCAB_TREE_FAISS_SHA256}  {VOCAB_TREE_FAISS}' | sha256sum -c -",
    )
    .pip_install(*IMAGE_PACKAGES, PYCOLMAP)
    .env(
        {
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONUNBUFFERED": "1",
            "COLMAP_VOCAB_TREE": VOCAB_TREE,
            "COLMAP4_VOCAB_TREE": VOCAB_TREE_FAISS,
            "COLMAP_NUM_THREADS": COLMAP_THREADS,
        }
    )
    .add_local_dir(LOCAL_CAPTURES, CAPTURES_DIR, ignore=_IGNORE, copy=True)
    .add_local_dir(LOCAL_PIPELINE, PIPELINE_DIR, ignore=_IGNORE, copy=True)
    .run_commands(
        "colmap -h | head -1",
        f"cd {PIPELINE_DIR} && python -c 'import remote, stages, captures_bridge, sfm'",
        # The pipeline finds the tree the way a stage will, or the build stops here.
        f"cd {PIPELINE_DIR} && python -c 'import sfm; assert sfm.vocab_tree_path(), "
        f'"no vocabulary tree at $COLMAP_VOCAB_TREE"\'',
        # And the global mapper is the one `global_sfm.py` was measured with.
        f"cd {PIPELINE_DIR} && python -c 'import pycolmap, global_sfm; "
        f"assert pycolmap.__version__ == global_sfm.PYCOLMAP_VERSION, pycolmap.__version__; "
        f'assert hasattr(pycolmap, "global_mapping")\'',
        # And `colmap: "4.2"` can build every option it sets on this wheel, and finds its
        # faiss tree the way the stage will.
        f"cd {PIPELINE_DIR} && python colmap4.py self-check --vocab-tree {VOCAB_TREE_FAISS}",
        f"cd {PIPELINE_DIR} && python -c 'import colmap4; assert colmap4.vocab_tree_path(), "
        f'"no faiss vocabulary tree at $COLMAP4_VOCAB_TREE"\'',
    )
)

app = modal.App("twin-pipeline")

# Keep CUDA photogrammetry out of the trainer image. Only the deploy host needs
# to import the build definition, including when the worker loads this module.
if modal.is_local():
    from mesh_image import base as mesh_base
    from mesh_image import with_guess, without_gpu

    def mesh_tools(base: modal.Image) -> modal.Image:
        return (
            # scipy only here: detail_blocks.py needs it, and the trainer image would build again.
            base.pip_install(*IMAGE_PACKAGES, "scipy==1.18.1")
            .env({"QT_QPA_PLATFORM": "offscreen", "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_XET": "1"})
            .add_local_file(HERE / "gsplat_build.py", "/root/gsplat_build.py", copy=True)
            .add_local_dir(LOCAL_CAPTURES, CAPTURES_DIR, ignore=_IGNORE, copy=True)
            .add_local_dir(LOCAL_PIPELINE, PIPELINE_DIR, ignore=_IGNORE, copy=True)
            .add_local_dir(REPO_ROOT / "tools/scan-to-scene", "/opt/scan-to-scene", ignore=_IGNORE, copy=True)
        )

    mesh_cpu_image = without_gpu(mesh_tools(mesh_base))
    mesh_image = mesh_tools(with_guess(mesh_base)).run_commands(
        "python -c 'import scipy.sparse.linalg, open3d, cv2'",
    )
else:
    mesh_image = mesh_cpu_image = image

#: When this module was imported (epoch seconds): in a container, when the container had
#: its image and its Python up -- the end of its cold start. With `remoteStartedAt` and the
#: runner's own submit time it splits a call's billed seconds into waiting for a GPU,
#: starting the container, and running (`_run`). Meaningless on the deploying machine,
#: where nothing reads it.
BOOTED_AT = time.time()


def _container_started_at(now: float) -> float | None:
    """When the container itself started (epoch seconds): `now` less the sandbox's own
    uptime, which is what `/proc/uptime` reads inside Modal's gVisor sandbox. Modal bills
    a container from its start, so this -- not the submit, which also counts the wait for
    a GPU, and not `BOOTED_AT`, which misses the image's mount and Python's start -- is
    where a cold call's bill begins (`cloud.billed_from`). None where the uptime is not
    the container's: a host's is days, and an hour is past any cold start."""
    try:
        uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return now - uptime if 0.0 <= uptime < 3600.0 else None


STARTED_AT = _container_started_at(BOOTED_AT)
#: Calls this container has served. The first is a cold start; a later one found the
#: container warm (Modal keeps it for its scale-down window) and paid no start at all.
_CALLS = [0]


class S3Transfer:
    """The pipeline's `Transfer`, over boto3, inside the container.

    A deliberate near-duplicate of `apps/api/app/worker/cloud.py`'s `ObjectStoreTransfer`,
    and the duplication is the cheaper of two bad options: the alternative is putting
    `apps/api` -- FastAPI, SQLAlchemy, the models -- into a GPU image so a container can
    read four object keys. `tools/pipeline` cannot hold it either, because it may not
    grow a `boto3`; that constraint is what keeps the pipeline importable by a worker
    that already has storage credentials and by a test that has none.

    The encoding is the one both other implementations use, and it has to stay that way:
    **a directory's members are objects under the key, a file is an object at the key.**
    A stage must behave the same whether its bytes came from R2, from MinIO or from a
    directory in a test.
    """

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        #: Object key -> (size, mtime_ns) of the file this instance last uploaded there.
        self._sent: dict[str, tuple[int, int]] = {}
        self._modified: dict[str, float] = {}

    def put(self, key: str, source: Path) -> int:
        """A directory is *mirrored*: members unchanged since this instance uploaded them
        are not sent again, and objects under the key with no member any more are deleted.

        Both for the checkpoint syncer, which puts `checkpoint/` every minute: a block run
        (tools/pipeline/blocks.py) keeps each finished block's splat there -- hundreds of
        megabytes -- and re-sending all of them every minute would be the syncer's whole
        job; and when it has merged them it deletes them, which must reach the bucket or
        the next restore brings them back. `LocalTransfer.put` already replaces the
        directory, so this is the encoding every implementation now agrees on.
        """
        if source.is_dir():
            members = sorted(p for p in source.rglob("*") if p.is_file())

            def one(member: Path) -> int:
                remote = f"{key}/{member.relative_to(source).as_posix()}"
                signature = _signature(member)
                if self._sent.get(remote) == signature:
                    return 0
                self._client.upload_file(str(member), self._bucket, remote)
                self._sent[remote] = signature
                return signature[0]

            moved = sum(_parallel(one, members))
            present = {f"{key}/{m.relative_to(source).as_posix()}" for m in members}
            for stale in self._listing(f"{key}/"):
                if stale not in present:
                    self._client.delete_object(Bucket=self._bucket, Key=stale)
                    self._sent.pop(stale, None)
            return moved
        self._client.upload_file(str(source), self._bucket, key)
        self._forget(key)
        return source.stat().st_size

    def _forget(self, key: str) -> None:
        """What this instance remembers uploading under `key` is no longer the truth."""
        for remote in [k for k in self._sent if k == key or k.startswith(f"{key}/")]:
            self._sent.pop(remote, None)

    def get(self, key: str, target: Path) -> int:
        """A directory's members are remembered as sent, as they are once downloaded: the
        object under the key *is* the file just written, so the checkpoint syncer's first
        `put` of that directory has nothing to send until the stage changes a file. It
        used to send everything it had just fetched -- a part's prior, and the join's
        every finished block (hundreds of megabytes) -- within its first minute."""
        self._forget(key)
        if self._head(key) is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            self._download(key, target)
            return target.stat().st_size

        def one(member: str) -> int:
            destination = target / member[len(key) + 1 :]
            destination.parent.mkdir(parents=True, exist_ok=True)
            self._download(member, destination)
            signature = _signature(destination)
            self._sent[member] = signature
            return signature[0]

        return sum(_parallel(one, self._listing(f"{key}/")))

    def get_file(self, key: str, target: Path) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except Exception as error:
            # botocore's `ClientError`, by what it carries.
            answer = getattr(error, "response", None) or {}
            if answer.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise
        target.parent.mkdir(parents=True, exist_ok=True)
        self._download(key, target)
        return True

    def _download(self, key: str, destination: Path) -> None:
        import os

        self._client.download_file(self._bucket, key, str(destination))
        # Retry identity uses file metadata, not another read of every native image.
        # Download time changes on every attempt; the object's modification time does
        # not. Populated by HEAD (a file) or the paginated listing (a directory).
        if key in self._modified:
            stamp = self._modified[key]
            os.utime(destination, (stamp, stamp))

    def exists(self, key: str) -> bool:
        return self._head(key) is not None or bool(self._listing(f"{key}/", limit=1))

    def delete(self, key: str) -> None:
        self._forget(key)
        if self._head(key) is not None:
            self._client.delete_object(Bucket=self._bucket, Key=key)
            return
        for member in self._listing(f"{key}/"):
            self._client.delete_object(Bucket=self._bucket, Key=member)

    def _head(self, key: str) -> dict[str, Any] | None:
        try:
            metadata = dict(self._client.head_object(Bucket=self._bucket, Key=key))
            if metadata.get("LastModified") is not None:
                self._modified[key] = metadata["LastModified"].timestamp()
            return metadata
        except Exception:
            # A 404 is the common case and not an error: `get` asks "is this one object
            # or a directory of them?" and this is how it finds out.
            return None

    def _listing(self, prefix: str, *, limit: int | None = None) -> list[str]:
        """Every key under `prefix`, paged to the end.

        Paged because a checkpoint or a tileset is easily more than one page, and a
        truncated listing restores half a checkpoint without saying so.
        """
        keys: list[str] = []
        token: str | None = None
        while True:
            extra = {"ContinuationToken": token} if token else {}
            page = self._client.list_objects_v2(Bucket=self._bucket, Prefix=prefix, **extra)
            for entry in page.get("Contents", []):
                keys.append(entry["Key"])
                if entry.get("LastModified") is not None:
                    self._modified[entry["Key"]] = entry["LastModified"].timestamp()
            if limit is not None and keys:
                return keys[:limit]
            token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
            if token is None:
                return keys


def _signature(path: Path) -> tuple[int, int]:
    """(size, mtime_ns): what `S3Transfer.put` compares to skip an unchanged member."""
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


#: Objects of one directory moved at once. A frames artifact is ~100 objects, and moving
#: them one request at a time is mostly round trips: the pose stage's measured 110 s of
#: non-COLMAP time is where that went (with the worker's side, `apps/api/app/worker/
#: cloud.py`, which does the same). Within botocore's default pool of ten connections.
TRANSFER_WORKERS = 8


def _parallel(work: Any, items: list[Any]) -> list[int]:
    """`work` over `items`, `TRANSFER_WORKERS` at a time; the first failure is raised."""
    if len(items) <= 1:
        return [work(item) for item in items]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=TRANSFER_WORKERS) as pool:
        return list(pool.map(work, items))


def _transfer() -> S3Transfer:
    """Built from the secret, inside the container, once per call.

    `region_name="auto"` and an explicit `s3v4` signature because the target is R2:
    botocore presigns SigV2 for every region except "auto", which is the dev/prod split
    `apps/api/app/storage/s3.py` documents at length and which no config inspection can
    see.
    """
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT_URL"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "auto"),
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    return S3Transfer(client, os.environ["OBJECT_STORAGE_BUCKET"])


def _run(request: dict[str, Any]) -> dict[str, Any]:
    """One stage. The whole body, so every per-tier function is the same three lines.

    `sys.path` rather than an install, because the pipeline is imported by bare module
    name. The import is inside the function so that this file can be read, and the App
    built, on a machine that has no pipeline mounted -- which is every machine that is
    not a Modal container.
    """
    entered = time.time()
    _CALLS[0] += 1
    if PIPELINE_DIR not in sys.path:
        sys.path.insert(0, PIPELINE_DIR)

    importing = time.monotonic()
    import remote
    import stages  # noqa: F401 - registers every shipped implementation
    from cloud import StageRequest
    from modal_adapter import CPU_TIERS

    imported_s = time.monotonic() - importing
    parsed = StageRequest.from_dict(request)
    root = Path("/tmp") / f"stage-{parsed.stage_id}-{uuid.uuid4().hex}"  # noqa: S108
    try:
        outcome = remote.execute(parsed, _transfer(), root).to_dict()
    finally:
        # The sandbox goes with the call. A warm container serves the next call from the
        # same disk, and a part's dataset, prior and splat are gigabytes it would inherit.
        shutil.rmtree(root, ignore_errors=True)
    # The container's side of a call's billed seconds (`cloud.CloudRunner` puts them
    # beside its own): when it was up, whether it was warm, the imports above, and when
    # the call ended -- a cold call is billed from `containerStartedAt` (or, without it,
    # `containerBootedAt`), a warm one from `remoteEnteredAt`, to `remoteFinishedAt`
    # (`cloud.billed_from`, `modal_adapter.ModalAdapter.poll`).
    started = {} if STARTED_AT is None else {"containerStartedAt": round(STARTED_AT, 3)}
    outcome["metrics"] = {
        **outcome["metrics"],
        **started,
        "containerBootedAt": round(BOOTED_AT, 3),
        "containerCall": _CALLS[0],
        "hostMemoryReservedGiB": CPU_TIERS.get(parsed.tier, (GPU_CPU_CORES, GPU_MEMORY_MIB))[1] / 1024,
        "remoteEnteredAt": round(entered, 3),
        "remoteImportS": round(imported_s, 2),
        "remoteFinishedAt": round(time.time(), 3),
    }
    return outcome


def _tiers() -> tuple[str, ...]:
    """The tiers `providers.py` offers Modal with, that `GPU_NAMES` has a name for.

    Read locally at deploy time. Named rather than inlined so CI can assert the deployed
    functions match it: a tier added to `providers.py` and silently not deployed here is
    a `submit` that fails on a lookup, hours later, on somebody's real capture.
    """
    if str(LOCAL_PIPELINE) not in sys.path:
        sys.path.insert(0, str(LOCAL_PIPELINE))
    from modal_adapter import CPU_TIERS, GPU_NAMES
    from providers import provider

    offered = provider("modal")
    known = set(GPU_NAMES) | set(CPU_TIERS)
    return tuple(t for t in (offered.tiers if offered is not None else ()) if t in known)


def _register() -> dict[str, Any]:
    """One `run_stage_<tier>` per tier Modal is offered with.

    Built in a loop rather than written out, so a tier added to `providers.py` cannot be
    silently missing here -- and so the GPU strings come from `GPU_NAMES`, which is the
    table that was wrong and is now tested.
    """
    from modal_adapter import CPU_TIERS, GPU_FALLBACKS, GPU_NAMES, fallback_tier

    functions: dict[str, Any] = {}
    for tier in TIERS:
        secrets = [modal.Secret.from_name("twin-object-storage")]
        if tier in CPU_TIERS:
            cores, memory_mib = CPU_TIERS[tier]
            functions[tier] = app.function(
                image=cpu_image,
                cpu=cores,
                memory=memory_mib,
                timeout=TIMEOUT_S,
                retries=RETRIES,
                name=f"run_stage_{tier}",
                secrets=secrets,
            )(_run)
            continue
        # Not `single_use_containers`: a warm container is reused only within Modal's
        # scale-down window (a head's for the first part, a last part's for the join), it
        # saves that call a cold start, and `remote.execute` now leaves it clean -- every
        # child process killed, the syncer joined, the sandbox removed. The slow part of
        # job 33bc1bff was a *fresh* container (`containerCall` 1), so one call per
        # container would not have saved it.
        functions[tier] = app.function(
            image=image,
            gpu=GPU_NAMES[tier],
            cpu=GPU_CPU_CORES,
            memory=GPU_MEMORY_MIB,
            timeout=TIMEOUT_S,
            retries=RETRIES,
            name=f"run_stage_{tier}",
            secrets=secrets,
        )(_run)
    # The same body over a ranked list of GPUs (`modal_adapter.GPU_FALLBACKS`): Modal
    # starts the call on the first type it has free, in order. For any call whose tier has
    # a fallback list (`ModalAdapter` picks it), so it does not queue while another GPU sits
    # idle; the container reports which it got (`remoteGpu`) and is priced at that tier.
    for tier, chain in GPU_FALLBACKS.items():
        if tier not in TIERS or not all(t in TIERS for t in chain):
            continue
        name = fallback_tier(tier)
        functions[name] = app.function(
            image=image,
            gpu=[GPU_NAMES[t] for t in chain],
            cpu=GPU_CPU_CORES,
            memory=GPU_MEMORY_MIB,
            timeout=TIMEOUT_S,
            retries=RETRIES,
            name=f"run_stage_{name}",
            secrets=[modal.Secret.from_name("twin-object-storage")],
        )(_run)
    return functions


#: The tiers this file deploys, and the tiers `ModalAdapter` may therefore ask for.
TIERS = _tiers()
FUNCTIONS = _register()

# A stage-specific toolchain, independent of the generic compute tiers.
#: Four surface steps at once (`surface_areas.MEMORY_BYTES`): 37 GB for a 104 second scan.
#: What it has above 16 GiB is 3 to 13 cents of a build, and not in its recorded cost.
MESH_MEMORY_MIB = 49152
run_stage_mesh_l4 = app.function(
    image=mesh_image,
    gpu="L4",
    # Reconstruction and texturing are CPU work: the recipe asks for 8 threads.
    cpu=(GPU_CPU_CORES, 8),
    memory=MESH_MEMORY_MIB,
    timeout=TIMEOUT_S,
    retries=RETRIES,
    name="run_stage_mesh_l4",
    secrets=[modal.Secret.from_name("twin-object-storage")],
)(_run)

# The quick build only paints: no GPU, a third of the price (`modal_adapter.QUICK_MESH`).
MESH_CPU_CORES, MESH_CPU_MEMORY_MIB = 8.0, 16384
run_stage_mesh_cpu8 = app.function(
    image=mesh_cpu_image,
    cpu=MESH_CPU_CORES,
    memory=MESH_CPU_MEMORY_MIB,
    timeout=TIMEOUT_S,
    retries=RETRIES,
    name="run_stage_mesh_cpu8",
    secrets=[modal.Secret.from_name("twin-object-storage")],
)(_run)


def _paint_model(data: bytes) -> tuple[bytes, dict[str, int]]:
    """A published model without its orange patches (`app.scripts.repaint_models`).

    No secrets and no storage: the caller has the file and keeps what comes back."""
    if PIPELINE_DIR not in sys.path:
        sys.path.insert(0, PIPELINE_DIR)
    from paint_gaps import paint

    return paint(data)


paint_model = app.function(
    image=cpu_image, cpu=2.0, memory=4096, timeout=1800, name="paint_model"
)(_paint_model)


def _cut_model(data: bytes) -> tuple[bytes, int]:
    """A published model as one file of detail blocks, and how many it holds
    (`app.scripts.cut_models`). No secrets and no storage, as `_paint_model`."""
    import tempfile

    if PIPELINE_DIR not in sys.path:
        sys.path.insert(0, PIPELINE_DIR)
    from block_pack import pack
    from detail_blocks import Settings, cut

    with tempfile.TemporaryDirectory() as made:
        folder, packed = Path(made) / "blocks", Path(made) / "model.blocks"
        # The machine reports the whole host's cores, not this container's.
        cut(data, folder, Settings(workers=int(MESH_CPU_CORES)))
        count = pack(folder, packed)
        return packed.read_bytes(), count


# The mesh step's image, for its gltfpack and scipy. LR4 took six minutes and 6 GB.
cut_model = app.function(
    image=mesh_cpu_image, cpu=MESH_CPU_CORES, memory=MESH_CPU_MEMORY_MIB, timeout=3600, name="cut_model"
)(_cut_model)
