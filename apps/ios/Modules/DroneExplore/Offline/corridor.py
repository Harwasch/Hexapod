"""Add diagnostic taps to the disposable simulation sources only."""

from pathlib import Path


def replace(file: Path, substitutions):
    text = file.read_text()
    for old, new in substitutions:
        if text.count(old) != 1:
            raise ValueError(f"Expected one occurrence of {old!r} in {file}")
        text = text.replace(old, new)
    file.write_text(text)


def install(compare, revision):
    sources = compare.sources

    def traced(root, module, commit):
        result = sources(root, module, commit)
        if module == "DroneTrack":
            stereo(compare, root, revision)
        if module == "DroneExplore":
            replace(
                root / module / "Explorer.swift",
                [
                    (
                        "    survey?.volume.ground = false",
                        """    if let s = survey, let c = pose.camera, c.sane {
      let f = c.rotate(Point(0,0,-1))
      let a = s.landmarks.visible(from:c.position,yaw:atan2(f.x,-f.z),pitch:asin(max(-1,min(1,f.y))),lens:profile.lens)
      print("ROOM_PRED",pose.time,a.count,a.cells)
    }
    survey?.volume.ground = false""",
                    )
                ],
            )
            replace(
                root / module / "Volume.swift",
                [
                    (
                        "  var last = -Double.infinity",
                        "  var traceClosed = Set<Key>()\n  var last = -Double.infinity",
                    ),
                    (
                        "          blocked.insert(Key(p + unit * s))",
                        """          let vk = Key(p + unit * s)
          if !spin && !blocked.contains(vk) && volume.state(vk) == .free && view.relativeError > 0 {
            print("ROOM_BAND",view.time,vk.x,vk.y,vk.z,x,y,z,distance,bound,view.relativeError,p.x,p.y,p.z,unit.x,unit.y,unit.z)
          }
          blocked.insert(Key(p + unit * s))""",
                    ),
                    (
                        "      mark(Key(p), solid: true)",
                        """      let voxel=Key(p)
      if state(voxel) != .solid { print("ROOM_VOTE",0,voxel.x,voxel.y,voxel.z,"mesh",state(voxel),0,0) }
      mark(Key(p), solid: true)""",
                    ),
                    (
                        "          mark(Key(sample), solid: true)",
                        """          let voxel=Key(sample)
          if state(voxel) != .solid { print("ROOM_VOTE",0,voxel.x,voxel.y,voxel.z,"mesh",state(voxel),0,0) }
          mark(Key(sample), solid: true)""",
                    ),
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
                        """      if volume.state(key) != .solid {
        let why = traceHits.contains(key) ? "hit" : traceAgreed.contains(key) ? "agreed" : "band"
        print("ROOM_VOTE",view.time,key.x,key.y,key.z,spin ? "spin-"+why : why,volume.state(key),bound,view.relativeError)
        if !spin && why=="band" && volume.state(key) == .free { traceClosed.insert(key) }
      } else if !spin && traceClosed.contains(key) {
        print("ROOM_REPEAT",view.time,key.x,key.y,key.z,free.contains(key))
      }
      volume.mark(key, solid: true)""",
                    ),
                    (
                        "      volume.mark(key, solid: false)",
                        """      let wasSolid = !spin && volume.state(key) == .solid
      volume.mark(key, solid: false)
      if wasSolid {
        if volume.state(key) == .free { traceClosed.remove(key) }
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


def stereo(compare, root, revision):
    """Overlay only the depth provider and its companion obstacle output."""

    def depth(path):
        return compare.source(revision, "DroneTrack/Sources/" + path).decode()

    cpp = root / "CTracking"
    stereo = cpp / "Stereo.hpp"
    current = stereo.read_text()
    provider = depth("CTracking/Stereo.hpp")
    # Observation.lag belongs to the tracker, including its motion limits.
    start = "struct Observation {"
    end = "struct Epipolar {"
    stereo.write_text(
        provider[: provider.index(start)]
        + current[current.index(start) : current.index(end)]
        + provider[provider.index(end) :]
    )
    # Preserve the tracker's Match.scale field in follow().
    patch = depth("CTracking/Patch.hpp")
    needle = "matches.push_back({m.point, p, m.poseSigma});"
    if patch.count(needle) != 1:
        raise ValueError("unexpected tracking scale")
    (cpp / "Patch.hpp").write_text(
        patch.replace(needle, "matches.push_back({m.point, p, m.poseSigma, m.scale});")
    )
    for path, needle in [
        ("CTracking/include/CTracking.h", "double dt_floor("),
        ("CTracking/Tracking.cpp", "double dt_floor("),
        ("DroneTrack/Tracker.swift", "      pending?.texture = fit.texture"),
    ]:
        (fragment,) = (row for row in depth(path).splitlines() if "dt_possible(" in row)
        f = root / path
        replace(
            f,
            [
                (
                    needle,
                    needle + "\n" + fragment
                    if path.endswith(".swift")
                    else fragment + "\n" + needle,
                )
            ],
        )

    replace(
        cpp / "Tracking.cpp",
        [
            (
                "  confidence *= quality;",
                r"""  confidence *= quality;
  std::printf("ROOM_MATCH %.9f %d %.8f %d %.8f %.8f %.8f %.8f %.8f\n",time,int(fit.count()),double(fit.support()),int(fit.cells),detail,quality,error,fit.rms,confidence);""",
            )
        ],
    )
    replace(
        stereo,
        [
            (
                "          out[index] = float(z);",
                r"""          if (!field)
            std::printf("ROOM_PAIR %.9f %d %d %.8f %.8f %.8f %.8f %.8f %.8f %.8f %.8f %.8f %.8f %.8f %.8f\n",
              now.time,x,y,norm(far->pose.p-now.pose.p),norm(near->pose.p-now.pose.p),far->time,near->time,z,common,translation,
              std::sqrt(1+anglePixels*anglePixels)*sa,0.5*std::abs(v-u)/u,std::sqrt(var),double(p.x),double(p.y));
          out[index] = float(z);""",
            )
        ],
    )
    stereo.write_text("#include <cstdio>\n" + stereo.read_text())
