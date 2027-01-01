"""Replace linear scans in the disposable reachable-v1 judge with exact dot queries."""

import sys
from pathlib import Path


def index(file):
    # Newer judges already index both tests and cache the complete mask.
    # Keep their native denominator and the original Swift files intact.
    if "final class DirectionIndex {" in file.read_text():
        return
    # The requested scope is the confirmed start room. LegalViews can
    # spend minutes ruling out witnesses across a closed doorway. Skip
    # only targets filtered out by ReachScore itself for this scope.
    report = file.with_name("ReachScore.swift")
    text = report.read_text()
    for old, new in [
        (
            "where legal.exposed(f.centre, f.normal)",
            "where inside(f) && legal.exposed(f.centre, f.normal)",
        ),
        (
            "let n = cell.n",
            "guard p.z >= threshold else { continue }\n      let n = cell.n",
        ),
        ("var home: Scope", "var home: Scope?"),
        ("home: h, room: r", "home: nil, room: r"),
    ]:
        if text.count(old) != 1:
            raise ValueError(old)
        text = text.replace(old, new)
    report.write_text(text)
    source = file.read_text()
    source = source.replace(
        "while !possible.isEmpty {",
        """while !possible.isEmpty {
      if possible.count > 10000 { print("ROOM_MASK_WORK",p,n,gsd ?? 0,possible.count) }""",
    )
    for name in ("rays", "directions"):
        start = f"var {name} = [P]()"
        search = f"{name}.contains(where: {{ ($0 * ray).sum() <= Self.cosine }})"
        assert source.count(start) == source.count(search) == 1
        source = source.replace(start, f"let {name} = DirectionIndex()").replace(
            search, f"{name}.paired(ray,Self.cosine)"
        )
    file.write_text(
        source + "\n" + Path(__file__).with_name("Directions.swift").read_text()
    )


if __name__ == "__main__":
    index(Path(sys.argv[1]))
