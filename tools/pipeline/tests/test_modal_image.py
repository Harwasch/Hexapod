"""The Modal image carries what the pipeline imports. Checked without `modal`.

`infra/modal/app.py`'s function body is `import remote, stages`, and `stages` imports
every stage module, so the container needs every third-party package any of them imports
at module level. The first version of that image installed two of them (boto3, numpy)
and none of `yaml`, `PIL` or `imageio_ffmpeg` -- an `ImportError` on the first GPU stage
anyone ran, found by replicating the image's venv, not by any test. This is that test:
the pipeline's own module-level imports, read with `ast`, against `IMAGE_PACKAGES`, read
out of `app.py` with `ast` too, so neither side needs `modal` installed.
"""

from __future__ import annotations

import ast
import ctypes
import runpy
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

import colmap4
import global_sfm
import sfm

PIPELINE = Path(__file__).resolve().parent.parent
APP = PIPELINE.parent.parent / "infra" / "modal" / "app.py"

#: Import name -> the distribution that provides it, where the two differ.
DISTRIBUTIONS = {"PIL": "pillow", "yaml": "pyyaml", "imageio_ffmpeg": "imageio-ffmpeg"}


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def _image_specs() -> set[str]:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign | ast.Assign):
            targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
            if any(isinstance(t, ast.Name) and t.id == "IMAGE_PACKAGES" for t in targets):
                assert node.value is not None
                value = ast.literal_eval(node.value)
                return set(value)
    raise AssertionError("app.py defines no IMAGE_PACKAGES")


def test_the_image_installs_every_package_the_pipeline_imports() -> None:
    local = {path.stem for path in PIPELINE.glob("*.py")}
    # The sibling project's modules, which the image copies beside the pipeline.
    local |= {path.stem for path in (PIPELINE.parent / "captures").glob("*.py")}
    third_party: set[str] = set()
    for path in PIPELINE.glob("*.py"):
        for name in _module_level_imports(path):
            if name in local or name in sys.stdlib_module_names or name == "__future__":
                continue
            third_party.add(DISTRIBUTIONS.get(name, name))

    packages = {spec.split(">")[0].split("=")[0].split("<")[0] for spec in _image_specs()}
    missing = sorted(third_party - packages)

    assert not missing, f"infra/modal/app.py IMAGE_PACKAGES lacks {missing}"


@pytest.mark.parametrize("name", ["numpy", "pillow"])
def test_pipeline_image_pins_match_the_tested_lock(name: str) -> None:
    locked = tomllib.loads((PIPELINE / "uv.lock").read_text())
    versions = {package["version"] for package in locked["package"] if package["name"] == name}
    assert len(versions) == 1
    assert f"{name}=={versions.pop()}" in _image_specs()


def test_the_mesh_image_has_the_tested_scipy() -> None:
    """detail_blocks.py imports it late, so the list of imports above does not see it."""
    locked = tomllib.loads((PIPELINE / "uv.lock").read_text())
    (version,) = {package["version"] for package in locked["package"] if package["name"] == "scipy"}
    assert f'base.pip_install(*IMAGE_PACKAGES, "scipy=={version}")' in APP.read_text()
    assert f'"scipy=={version}", *PINS)' in APP.with_name("mesh_bench.py").read_text()


def test_the_image_puts_captures_beside_the_pipeline() -> None:
    """`captures_bridge` finds the packer at `../captures`; a copy anywhere else is an
    import error on the first stage, however complete the package list is."""
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    values = {
        target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id in {"PIPELINE_DIR", "CAPTURES_DIR"}
    }

    assert Path(values["CAPTURES_DIR"]) == Path(values["PIPELINE_DIR"]).parent / "captures"


def _constants(*names: str) -> dict[str, object]:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    return {
        target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id in names
    }


def test_the_cpu_image_pins_the_vocabulary_tree_colmap_3_9_reads() -> None:
    """Loop detection needs the tree in the image `pose` runs in, at the path the
    pipeline looks for. The FLANN-format file, not 3.11's `vocab_tree_faiss_*`, which
    COLMAP 3.9.1 cannot load; and pinned by sha256, so a changed file fails the build."""
    values = _constants("VOCAB_TREE_URL", "VOCAB_TREE_SHA256", "VOCAB_TREE")
    url, digest, path = (
        str(values[k]) for k in ("VOCAB_TREE_URL", "VOCAB_TREE_SHA256", "VOCAB_TREE")
    )

    assert url.startswith("https://") and url.endswith("/vocab_tree_flickr100K_words32K.bin")
    assert Path(path).name == "vocab_tree_flickr100K_words32K.bin"
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    source = APP.read_text(encoding="utf-8")
    assert f'"{sfm.VOCAB_TREE_ENV}": VOCAB_TREE' in source
    assert "sha256sum -c" in source


def test_the_cpu_image_pins_the_faiss_tree_colmap_4_2_reads_and_checks_it_loads() -> None:
    """`colmap: "4.2"` cannot read the FLANN tree above; it gets the faiss build of the
    same 32K-word tree, pinned by sha256, and the build loads it through pycolmap."""
    values = _constants("VOCAB_TREE_FAISS_URL", "VOCAB_TREE_FAISS_SHA256", "VOCAB_TREE_FAISS")
    url, digest, path = (
        str(values[k])
        for k in ("VOCAB_TREE_FAISS_URL", "VOCAB_TREE_FAISS_SHA256", "VOCAB_TREE_FAISS")
    )

    assert url.startswith("https://") and url.endswith("/vocab_tree_faiss_flickr100K_words32K.bin")
    assert Path(path).name == "vocab_tree_faiss_flickr100K_words32K.bin"
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    source = APP.read_text(encoding="utf-8")
    assert f'"{colmap4.VOCAB_TREE_ENV}": VOCAB_TREE_FAISS' in source
    assert "sha256sum -c" in source
    assert "python colmap4.py self-check --vocab-tree {VOCAB_TREE_FAISS}" in source


def test_the_cpu_image_installs_the_pycolmap_the_global_mapper_was_measured_with() -> None:
    """`mapper: global` runs pycolmap in the image's own Python; a different version is a
    mapper nobody here has scored against the rendered orbit (global_sfm.py)."""
    pinned = str(_constants("PYCOLMAP")["PYCOLMAP"])

    assert pinned == f"pycolmap=={global_sfm.PYCOLMAP_VERSION}"
    assert ".pip_install(*IMAGE_PACKAGES, PYCOLMAP)" in APP.read_text(encoding="utf-8")


def test_gpu_functions_reserve_cpu_and_size_their_thread_pools_to_it() -> None:
    """A GPU function with no `cpu=` is reserved 0.125 of a core, and the trainer is fed
    by CPU: every GPU function (the fallback lists too) reserves cores and memory, and
    the image caps the thread pools that would otherwise size themselves to the host."""
    values = _constants("GPU_CPU_CORES", "GPU_MEMORY_MIB")
    cores, memory = float(str(values["GPU_CPU_CORES"])), int(str(values["GPU_MEMORY_MIB"]))
    assert cores >= 2.0 and memory >= 4096
    source = APP.read_text(encoding="utf-8")
    assert source.count("cpu=GPU_CPU_CORES") == 2
    assert source.count("cpu=(GPU_CPU_CORES, 8)") == 1
    assert source.count("memory=GPU_MEMORY_MIB") == 2
    assert source.count("memory=MESH_MEMORY_MIB") == 1
    assert "**THREAD_ENV" in source
    for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        assert f'"{variable}": "{int(2 * cores)}"' in source


def test_the_mesh_machine_holds_what_the_areas_may_use() -> None:
    import surface_areas

    reserved = int(str(_constants("MESH_MEMORY_MIB")["MESH_MEMORY_MIB"])) * 2**20
    assert 0.85 * reserved >= surface_areas.MEMORY_BYTES


def test_the_reservation_that_is_priced_is_the_one_that_is_deployed() -> None:
    """`costUsd` adds the GPU functions' CPU and memory reservation to the GPU's rate
    (`modal_adapter.reservation_rate`); a reservation changed in `app.py` and not there
    would be a cost that no longer matches what Modal bills."""
    from modal_adapter import GPU_RESERVATION

    values = _constants("GPU_CPU_CORES", "GPU_MEMORY_MIB")
    deployed = (float(str(values["GPU_CPU_CORES"])), int(str(values["GPU_MEMORY_MIB"])))
    assert deployed == GPU_RESERVATION


def test_colmap_is_capped_to_the_cpu_box_s_reservation() -> None:
    """COLMAP's -1 is every core the container can see -- the host's, dozens of them, each
    a SIFT thread holding a frame's scale space in 8 GiB. The CPU image says how many the
    `cpu4` reservation has, and the pose stage reads it (`sfm.default_threads`)."""
    from modal_adapter import CPU_TIERS

    threads = str(_constants("COLMAP_THREADS")["COLMAP_THREADS"])
    assert int(threads) == int(2 * CPU_TIERS["cpu4"][0])
    assert f'"{sfm.THREADS_ENV}": COLMAP_THREADS' in APP.read_text(encoding="utf-8")
    assert sfm.default_threads({sfm.THREADS_ENV: threads}) == 8
    assert sfm.default_threads({}) is None
    assert sfm.default_threads({sfm.THREADS_ENV: "lots"}) is None
    assert sfm.default_threads({sfm.THREADS_ENV: "0"}) is None


def test_source_build_is_pinned_and_gets_dedicated_compile_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = _constants("CUDA_BASE", "TORCH_INDEX", "GSPLAT_COMMIT", "CUDA_ARCHS")
    assert values == {
        "CUDA_BASE": "nvidia/cuda:12.8.1-devel-ubuntu22.04",
        "TORCH_INDEX": "https://download.pytorch.org/whl/cu128",
        "GSPLAT_COMMIT": "512d366b67073d77ca099ede742683c165dfc23b",
        "CUDA_ARCHS": "8.0",
    }
    # Modal mounts app.py alone; all three runtime images need its sibling import.
    assert APP.read_text().count('.add_local_file(HERE / "gsplat_build.py"') == 3
    tree = ast.parse(APP.read_text())
    build = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "run_function"
    )
    resources = {
        k.arg: ast.literal_eval(k.value)
        for k in build.keywords
        if k.arg in {"cpu", "memory", "timeout"}
    }
    assert resources == {"cpu": (16, 16), "memory": (48000, 48000), "timeout": 7200}
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: calls.append((a, kw)))
    compile_gsplat = runpy.run_path(str(APP.with_name("gsplat_build.py")))["compile_gsplat"]
    compile_gsplat("/opt/trainer/bin/pip", "/opt/gsplat", "8.0")
    args, kwargs = calls[0]
    assert args[0] == [
        "/opt/trainer/bin/pip",
        "install",
        "--no-deps",
        "--no-build-isolation",
        "/opt/gsplat",
    ]
    assert kwargs["check"] is True
    assert {
        k: kwargs["env"][k]
        for k in ("TORCH_CUDA_ARCH_LIST", "CUDA_HOME", "MAX_JOBS", "BUILD_EXPERIMENTAL")
    } == {
        "TORCH_CUDA_ARCH_LIST": "8.0",
        "CUDA_HOME": "/usr/local/cuda",
        "MAX_JOBS": "16",
        "BUILD_EXPERIMENTAL": "0",
    }


def test_smoke_targets_named_app_and_cleans_private_prefix_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise main's wiring without rendering frames, contacting Modal or touching R2.
    namespace = runpy.run_path(str(APP.with_name("smoke.py")))
    main = namespace["main"]
    deleted = []
    apps = []

    class Transfer:
        def delete(self, key: str) -> None:
            deleted.append(key)

    def execute(recipe: Any, work: Any, runners: Any) -> None:
        assert recipe.stages[0].gpu.tier == "cpu4"
        assert recipe.stages[1].gpu.tier == "l4"
        raise RuntimeError("trainer failure")

    monkeypatch.setattr(
        sys, "argv", ["smoke.py", "--app", "isolated-upgrade", "--work", str(tmp_path)]
    )
    monkeypatch.setattr(namespace["tree_frames"], "render_orbit", lambda *a, **kw: None)
    monkeypatch.setitem(main.__globals__, "_s3_transfer", Transfer)
    monkeypatch.setitem(main.__globals__, "ModalAdapter", lambda name: apps.append(name))
    monkeypatch.setitem(main.__globals__, "execute", execute)
    with pytest.raises(RuntimeError, match="trainer failure"):
        main()
    assert apps == ["isolated-upgrade"]
    assert len(deleted) == 1 and deleted[0].startswith("runs/smoke-")


@pytest.mark.parametrize("missing", [None, "packed", "test_every"])
def test_holdout_build_check_rejects_incompatible_renderer_or_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str | None
) -> None:
    import inspect
    from types import SimpleNamespace

    import holdout_error

    def callable_with(names: str) -> Any:
        def function() -> None:
            pass

        function.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [
                inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY)
                for n in names.split()
                if n != missing
            ]
        )
        return function

    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(__version__="stand-in"))
    monkeypatch.setitem(
        sys.modules,
        "gsplat",
        SimpleNamespace(
            rasterization=callable_with(
                "means quats scales opacities colors viewmats Ks "
                "width height sh_degree packed rasterize_mode"
            )
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "datasets.colmap",
        SimpleNamespace(
            Dataset=object, Parser=callable_with("data_dir factor normalize test_every")
        ),
    )
    args = ["--trainer", str(tmp_path / "simple_trainer.py"), "--self-check"]
    if missing:
        with pytest.raises(ValueError, match="signature changed"):
            holdout_error.main(args)
    else:
        assert holdout_error.main(args) == 0


def test_mesh_has_a_dedicated_l4_function_and_bundled_scene_tools() -> None:
    from modal_adapter import CPU_TIERS

    source = APP.read_text()
    assert 'name="run_stage_mesh_l4"' in source
    assert "image=mesh_image," in source
    # The quick build's own machine is the tier the adapter prices.
    assert 'name="run_stage_mesh_cpu8"' in source
    cores, memory = CPU_TIERS["cpu8"]
    assert f"MESH_CPU_CORES, MESH_CPU_MEMORY_MIB = {cores}, {memory}" in source
    assert '"/opt/scan-to-scene"' in source
    assert "OpenMVS_USE_CUDA=ON" in APP.with_name("mesh_image.py").read_text()


@pytest.mark.skipif(not shutil.which("gcc") or not shutil.which("nm"), reason="needs gcc and nm")
def test_the_stand_in_driver_says_there_is_no_gpu(tmp_path: Path) -> None:
    """OpenMVS will not start without libcuda.so.1, and prints the name of any error."""
    source = APP.with_name("mesh_image.py").read_text()
    template = next(
        ast.literal_eval(node.value)
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "NO_GPU_SOURCE"
    )
    (tmp_path / "driver.c").write_text(
        "int cuInit(int f) { return 34; } int cuMemAlloc_v2(void) { return 34; }"
        "int cuGetErrorName(int e, const char **s) { return 34; }"
        "int cuGetErrorString(int e, const char **s) { return 34; } int other(void) { return 1; }"
    )
    build = ["gcc", "-shared", "-fPIC", "-w", "-o"]
    subprocess.run([*build, "driver.so", "driver.c"], cwd=tmp_path, check=True)
    made = subprocess.run(
        ["sh", "-c", template.format(stub="driver.so")],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    (tmp_path / "stand_in.c").write_text(made)
    subprocess.run([*build, "stand_in.so", "stand_in.c"], cwd=tmp_path, check=True)
    library = ctypes.CDLL(str(tmp_path / "stand_in.so"))
    assert library.cuInit(0) == library.cuMemAlloc_v2() == 100
    for call in (library.cuGetErrorName, library.cuGetErrorString):
        name = ctypes.c_char_p()
        assert call(100, ctypes.byref(name)) == 0
        assert name.value == b"no GPU"
    assert "other" not in made


def test_only_the_machine_without_a_gpu_gets_the_stand_in_driver() -> None:
    source = APP.read_text()
    assert "run_stage_mesh_cpu8 = app.function(\n    image=mesh_cpu_image," in source
    assert "run_stage_mesh_l4 = app.function(\n    image=mesh_image," in source
    # The cutter asks for no GPU either.
    assert "cut_model = app.function(\n    image=mesh_cpu_image, cpu=" in source
    assert source.count("image=mesh_cpu_image") == 2


def test_only_the_mesh_l4_gets_the_offline_depth_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    # Record what the image builder actually hands to pip and the shell.
    monkeypatch.setitem(sys.modules, "modal", MagicMock())
    mesh = runpy.run_path(str(APP.with_name("mesh_image.py")))
    base = MagicMock()
    mesh["with_guess"](base)
    base.pip_install.assert_called_once_with("scipy==1.18.1", "open3d==0.19.0")
    commands = base.pip_install.return_value.run_commands
    shell = "\n".join(commands.call_args.args)
    assert "python -m venv /opt/guess" in shell
    assert "/opt/guess/bin/python -m pip install torch==2.5.1 torchvision==0.20.1" in shell
    assert "xformers==0.0.28.post3" in shell and " addict" in shell
    assert mesh["DA3_COMMIT"] == "3d835ec1a5802d64a8b8b15f817a1ab54809bfe4"
    assert f"Depth-Anything-3@{mesh['DA3_COMMIT']}" in shell
    assert f'DA3_COMMIT = "{mesh["DA3_COMMIT"]}"' in APP.with_name("live_vision.py").read_text()
    assert mesh["GUESS_REPO"] == "depth-anything/DA3-BASE"
    assert mesh["GUESS_REVISION"] == "f4a6c9b3c95e41c82048423d3493a81ec3fa810e"
    assert f"snapshot_download('{mesh['GUESS_REPO']}', revision='{mesh['GUESS_REVISION']}'" in shell
    assert "HF_HUB_OFFLINE=1 /opt/guess/bin/python" in shell
    assert "DepthAnything3.from_pretrained('/opt/guess/weights')" in shell
    commands.return_value.env.assert_called_once_with(
        {"GUESS_PYTHON": "/opt/guess/bin/python", "GUESS_WEIGHTS": "/opt/guess/weights"}
    )
    source = APP.read_text()
    assert "mesh_cpu_image = without_gpu(mesh_tools(mesh_base))" in source
    assert "mesh_image = mesh_tools(with_guess(mesh_base))" in source
    assert "import scipy.sparse.linalg, open3d, cv2" in source
    assert source.count("with_guess(") == 1
    assert source.count("image=mesh_image,") == 1
    assert not any(s.split("=")[0] in {"scipy", "open3d"} for s in _image_specs())
