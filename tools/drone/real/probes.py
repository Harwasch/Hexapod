"""Read-only diagnostics inserted in the scratch replay build only."""


def instrument(src):
    file = src / "CTracking/Tracking.cpp"
    text = file.read_text()
    # Only the comparisons explicitly requesting the audit pay the extra
    # descriptor pass. No updates to the tracker's state.
    text = "#include <cstdlib>\n#include <cstdio>\n" + text.replace(
        "if (points.size() < 12)",
        """if (std::getenv("REPLAY_TRACE")) std::fprintf(stderr,"k %zu\\n",points.size());
  if (points.size() < 12)""",
    )
    a = text.index("DTResult dt_track(")
    b = text.index("return {fit.pose.ar()", a)
    body = text[a:b]
    body = body.replace(
        "Image frame(l, y);",
        """Image frame(l, y);
  const bool tracing = std::getenv("REPLAY_TRACE");
  if (tracing) {
    auto corners = frame.corners();
    size_t pairs = 0;
    for (const auto &ref : s->spin)
      pairs = std::max(pairs, associate(ref, corners).size());
    std::fprintf(stderr, "r %.17g %zu %zu\\n",time,corners.size(),pairs);
  }""",
    )
    reasons = [
        '"speed"',
        '"light-periodic-repeat"',
        '"frozen"',
        's->drift > .14 ? "drift" : "no-supported-fit"',
        '"step-turn"',
        '"refind"',
    ]
    parts = body.split("return {};")
    if len(parts) != len(reasons) + 1:
        raise ValueError("review tracker rejection probes")
    body = parts[0] + "".join(
        'if (tracing) std::fprintf(stderr,"v %s\\n",' + reason + "); return {};" + part
        for reason, part in zip(reasons, parts[1:])
    )
    body += r"""
  if (tracing) {
    const char *reason = hold ? "confirm" : confidence == 0 ? "upright" :
       s->ephemeral ? "ephemeral" : confidence > .5 ? "candidate" :
       quality * count / 50. <= .5 ? "support-quality" :
       quality * fit.cells / 8. <= .5 ? "spread-quality" :
       quality * .05 / error <= .5 ? "uncertainty-quality" : "quality";
    std::fprintf(stderr,"v %s %d %d %.6g %.6g\n",reason,count,fit.cells,quality,confidence);
  }
"""
    file.write_text(text[:a] + body + text[b:])
    volume = src / "Replay/Volume.swift"
    s = volume.read_text().replace(
        "var free = Set<Key>()",
        """var free = Set<Key>()
    let traceKeys = spin && ProcessInfo.processInfo.environment["REPLAY_CARVE"] != nil
    var witnesses = [Key:(Int,Int,Double,Double)]()""",
    )
    s = s.replace(
        "            free.insert(key)",
        """            if traceKeys && witnesses[key] == nil { witnesses[key] = (x,y,z,clear) }
            free.insert(key)""",
    )
    marker = "for key in free where !blocked.contains(key) && !withheld.contains(key) {"
    s = s.replace(
        marker,
        marker
        + """
      if let v = witnesses[key] {
        print("w", key.x, key.y, key.z, view.time, v.0, v.1, v.2, v.3)
      }""",
        1,
    )
    if 'print("w"' not in s:
        raise ValueError("no carve probe")
    volume.write_text(s)
