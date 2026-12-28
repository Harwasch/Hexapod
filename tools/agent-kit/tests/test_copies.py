from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1]
LIVE = KIT.parent / "live"


@pytest.mark.parametrize(
    "name", ["scene_parts", "photo_patch", "asset", "rendering", "judge", "vision", "held_split"]
)
def test_identical_to_live(name: str) -> None:
    path = Path("agent") / f"{name}.py"
    assert (KIT / path).read_bytes() == (LIVE / path).read_bytes()


@pytest.mark.parametrize(
    "module,source,start,end",
    [
        ("camera", "agent/evidence.py", "def bounded(", "def stored_digest("),
        ("camera", "buildup/geometry.py", "def supported_depth(", "def grid("),
        ("geometry", "agent/geometry.py", "cv2.setNumThreads(", "def sample("),
        ("scan_assets", "agent/scan_assets.py", "def photo_catalog(", "def prepare("),
        (
            "validation",
            "agent/analysis_tools.py",
            "#: Optional object hints",
            "def training_cloud(",
        ),
    ],
)
def test_live_excerpts(module: str, source: str, start: str, end: str) -> None:
    # Omit the home runner's unrelated live-service, training and packet imports.
    original = (LIVE / source).read_bytes()
    excerpt = original[original.index(start.encode()) : original.index(end.encode())].rstrip()
    assert excerpt in (KIT / "agent" / f"{module}.py").read_bytes()
