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
    # Preserve flow separately. It can carry points of either origin.
    for marker, replacement in (
        ("bool mapped = false", "bool replayFlow = false;\n  bool mapped = false"),
        ("s.ephemeral = false;", "s.replayFlow = false;\n  s.ephemeral = false;"),
        (
            "error = std::max(error, s.spinError);",
            "s.replayFlow = !found;\n  error = std::max(error, s.spinError);",
        ),
    ):
        if text.count(marker) != 1:
            raise ValueError("review tracker source probes")
        text = text.replace(marker, replacement)
    a = text.index("DTResult dt_track(")
    b = text.index("return {fit.pose.ar()", a)
    body = text[a:b]
    body = body.replace(
        "Image frame(l, y);",
        """Image frame(l, y);
  const bool tracing = std::getenv("REPLAY_TRACE");
  auto replayArea = [&](const Matches &matches) {
    unsigned long long occupied = 0;
    for (const auto &m : matches) {
      int x = int((m.pixel.x + .5) * 8 / frame.k.w);
      int y = int((m.pixel.y + .5) * 6 / frame.k.h);
      if (x >= 0 && x < 8 && y >= 0 && y < 6)
        occupied |= 1ULL << (y * 8 + x);
    }
    return __builtin_popcountll(occupied);
  };
  if (tracing) {
    auto corners = frame.corners();
    Matches best;
    for (const auto &ref : s->spin) {
      auto matches = associate(ref, corners);
      if (matches.size() > best.size()) best = std::move(matches);
    }
    std::fprintf(stderr, "r %.17g %zu %zu %d\\n",time,corners.size(),best.size(),replayArea(best));
  }""",
    )
    marker = "auto fit = update(*s, frame, time, error, guess);"
    if body.count(marker) != 1:
        raise ValueError("review fit probe")
    body = body.replace(
        marker,
        marker
        + r"""
  if (tracing) {
    int origin = s->ephemeral ? 4 : s->mapped ? 2 : s->replayFlow ? 3 : 1;
    std::fprintf(stderr,"g %.17g %d %d %d\n", time, fit.count(), replayArea(fit.inliers), origin);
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
    let reportVotes = spin && ProcessInfo.processInfo.environment["REPLAY_CELLS"] != nil
    var rays = [Key:[Int]]()
    var witnesses = [Key:(Int,Int,Double,Double)]()""",
    )
    s = s.replace(
        "            free.insert(key)",
        """            if reportVotes && rays[key]?.last != y*w+x { rays[key,default:[]].append(y*w+x) }
            if traceKeys && witnesses[key] == nil { witnesses[key] = (x,y,z,clear) }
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
    # Emit actual accepted votes after the blocked/withheld veto. Whether
    # this specific vote opens the tile depends on its previous solid state.
    end = "    }\n    for key in candidates where !blocked.contains(key) && !withheld.contains(key) {"
    blocked = "      volume.mark(key, solid: true)"
    if s.count(end) != 1 or s.count(blocked) != 1:
        raise ValueError("review carve state transitions")
    s = (
        s.replace(
            marker,
            marker + "\n      let wasFree = reportVotes && volume.state(key) == .free",
        )
        .replace(
            end,
            """
      if reportVotes, let hits = rays[key] {
        let opens = !wasFree && volume.state(key) == .free
        print("c", key.x, key.y, key.z, view.time, opens ? 1 : 0,
              hits.map { String($0) }.joined(separator:" "))
      }\n"""
            + end,
        )
        .replace(
            blocked,
            blocked + '\n      if reportVotes { print("b", key.x, key.y, key.z) }',
        )
    )
    if 'print("w"' not in s:
        raise ValueError("no carve probe")
    volume.write_text(s)
