"""Add diagnostic taps to the disposable simulation sources only."""

from pathlib import Path


def replace(file: Path, substitutions):
    text = file.read_text()
    for old, new in substitutions:
        if text.count(old) != 1:
            raise ValueError(f"Expected one occurrence of {old!r} in {file}")
        text = text.replace(old, new)
    file.write_text(text)


def install(compare):
    sources = compare.sources

    def traced(root, module, commit):
        result = sources(root, module, commit)
        if module == "DroneExplore":
            replace(
                root / module / "Volume.swift",
                [
                    (
                        "    var blocked = Set<Key>()",
                        """    var traceHits = Set<Key>(), traceAgreed = Set<Key>()
    var blocked = Set<Key>()""",
                    ),
                    (
                        "            blocked.insert(k)",
                        """            traceAgreed.insert(k)
            blocked.insert(k)""",
                    ),
                    (
                        "        blocked.insert(hit)",
                        """        traceHits.insert(hit)
        blocked.insert(hit)""",
                    ),
                    (
                        "      volume.mark(key, solid: true)",
                        """      if !spin && volume.state(key) != .solid {
        let why = traceHits.contains(key) ? "hit" : traceAgreed.contains(key) ? "agreed" : "band"
        print("ROOM_VOTE",view.time,key.x,key.y,key.z,why,volume.state(key),bound,view.relativeError)
      }
      volume.mark(key, solid: true)""",
                    ),
                    (
                        "      volume.mark(key, solid: false)",
                        """      let wasSolid = !spin && volume.state(key) == .solid
      volume.mark(key, solid: false)
      if wasSolid {
        print("ROOM_RAY",view.time,key.x,key.y,key.z,volume.state(key),bound)
      }""",
                    ),
                ],
            )
        return result

    compare.sources = traced
    replace(
        compare.HERE / "benchmark/CeilingMap.swift",
        [
            (
                "      survey?.volume.mark(k, solid: true)",
                """      print("ROOM_VOTE",view.time,k.x,k.y,k.z,"ideal",survey!.volume.state(k),0,0)
      survey?.volume.mark(k, solid: true)""",
            )
        ],
    )
