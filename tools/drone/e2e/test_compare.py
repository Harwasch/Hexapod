import io
import tarfile

import pytest
from compare import sources, summary


def test_untested_controls_and_early_stop_stay_visible():
    data = [
        {
            "cause": "guard",
            "reason": "stale",
            "direct": {"lock": True},
            "directCause": "usable",
            "fix": {"lock": True, "bound": 0.05, "error": 0.06},
        }
    ]
    outcome = {
        "tracker": "DroneTracker",
        "truncated": True,
        "landed": False,
        "contact": False,
        "coarse": 0,
        "close": 0,
    }
    report = summary(data, outcome)
    assert report["Motion blur"] == "—"
    assert report["Guard · other details"] == "stale 1"
    assert report["Beyond bound"] == "1"
    assert report["End"] == "window ended"
    outcome["tracker"] = "fake"
    with pytest.raises(ValueError):
        summary(data, outcome)


@pytest.mark.parametrize(
    "name",
    ["DroneExplore/../unsafe", "DroneKit/foreign", "/absolute", "DroneExplore/link"],
)
def test_selection_accepts_only_module_sources(tmp_path, monkeypatch, name):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        item = tarfile.TarInfo(name)
        if name.endswith("link"):
            item.type = tarfile.SYMTYPE
            item.linkname = "bad"
        archive.addfile(item)
    monkeypatch.setattr("subprocess.check_output", lambda args: data.getvalue())
    with pytest.raises(ValueError, match="Unexpected"):
        sources(tmp_path, "DroneExplore", "a" * 40)
    assert not list(tmp_path.iterdir())
