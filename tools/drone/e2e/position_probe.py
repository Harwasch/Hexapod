"""Read-only counters for a disposable position bench, pinned to ea9853aa5.

Follow the section F team's public probes.py event names. Never install
these counters in a flight build. Refuse a changed set of early returns.
"""

import shutil
from pathlib import Path


def replace(text, marker, replacement):
    if text.count(marker) != 1:
        raise ValueError(f"Review observation point {marker}")
    return text.replace(marker, replacement)


def install(root):
    entry = root / "Compare/Entry.swift"
    shutil.copy(Path(__file__).parent / "benchmark/Position.swift", entry.parent)
    # No way to command a vehicle from the diagnostic executable.
    prefix = entry.read_text().split('    if args[1] == "pack"')[0]
    entry.write_text(prefix + '''    guard args.count == 7, args[1] == "position", seed == 2,
      ["home", "factory", "ranch"].contains(args[2]) else { exit(2) }
    try await positionCheck(Site(args[2], seed: seed))
  }
}
''')
    # A single display treatment affects phone and aircraft alike, preserving
    # the geometry, illumination and random draws of the original renderer.
    renderer = root / "DroneSimulated/Render.swift"
    marker = "    // Diffuse skylight"
    text = replace(renderer.read_text(), marker, "    if plainSurfaces { k = 1 }\n" + marker)
    renderer.write_text(text + '\nprivate let plainSurfaces = ProcessInfo.processInfo.environment["POSITION_PLAIN"] == "1"\n')
    track = root / "CTracking/Tracking.cpp"
    track.write_text(counters(track.read_text()))
    pad = root / "CTracking/Pad.hpp"
    text = replace(pad.read_text(), "    if (candidates.size() < 3)", r'''    if (std::getenv("POSITION_DETAIL"))
      std::fprintf(stderr,"@candidates %zu\n", candidates.size());
    if (candidates.size() < 3)''')
    text = replace(text, "      if (view.visible.size() >= 24", r'''      if (std::getenv("POSITION_DETAIL")) {
        int range = 0, inside = 0;
        for (auto &m : ref.points) {
          V q = seed.local(m.point);
          if (q.z < .5 || norm(q) > 5 || norm(m.point - ref.pose.p) > 5) continue;
          ++range;
          if (lens.inside(lens.project(q),16)) ++inside;
        }
        std::fprintf(stderr,"@visible %zu %zu %d %d %d %zu\n",i,view.visible.size(),
          __builtin_popcount(cells),range,inside,ref.points.size());
      }
      if (view.visible.size() >= 24''')
    text = replace(text, "        if (agree >= 16)", r'''        if (std::getenv("POSITION_DETAIL"))
          std::fprintf(stderr,"@agree %zu %d\n",shared.size(),agree);
        if (agree >= 16)''')
    text = replace(text, "    if (fit.count() < 24", r'''    if (std::getenv("POSITION_DETAIL"))
      std::fprintf(stderr,"@pad %zu %d %d %g %g\n",all.size(),fit.count(),fit.cells,fit.rms,norm((fit.pose.q.inverse()*seed.q).v));
    if (fit.count() < 24''')
    text = replace(text, "    if (supporting < 2", r'''    if (std::getenv("POSITION_DETAIL"))
      std::fprintf(stderr,"@unique %d %d\n",supporting,unique);
    if (supporting < 2''')
    pad.write_text('#include <cstdio>\n#include <cstdlib>\n' + text)
    survey = root / "CTracking/Survey.hpp"
    text = replace(survey.read_text(), "    if (sparse && !ready)", r'''    if (std::getenv("POSITION_DETAIL"))
      std::fprintf(stderr,"@centres %zu\n",centres.size());
    if (sparse && !ready)''')
    text = replace(text, "    if (fit.count() < 24", r'''    if (std::getenv("POSITION_DETAIL"))
      std::fprintf(stderr,"@survey %zu %d %d %g\n", all.size(),fit.count(),fit.cells,fit.rms);
    if (fit.count() < 24''')
    survey.write_text('#include <cstdio>\n#include <cstdlib>\n' + text)


def counters(text):
    text = '#include <cstdio>\n#include <cstdlib>\n' + text
    text = replace(text, "  if (points.size() < 12)", r'''  if (std::getenv("POSITION_DETAIL")) {
    Camera dk(dl);
    int valid = 0;
    for (auto f : frame.corners()) {
      auto p = dk.project(frame.k.ray(f.pixel));
      if (!dk.inside(p, 1)) continue;
      float d = depth[int(p.y + .5) * dk.w + int(p.x + .5)];
      valid += d > .2 && d < 15;
    }
    std::fprintf(stderr,"@key %zu %zu %d\n",frame.corners().size(),points.size(),valid);
  }
  if (points.size() < 12)''')
    text = replace(text, "  if (result && s->survey.ready)", r'''  if (std::getenv("POSITION_DETAIL")) {
    auto stats = s->survey.stats;
    std::fprintf(stderr,"@start %d %zu %d %d %d %d %d %d\n",result,s->pad.views.size(),
      int(s->survey.ready),stats.lidar,stats.near,stats.middle,stats.far,stats.bearings);
  }
  if (result && s->survey.ready)''')
    a = text.index("DTResult dt_track(")
    b = text.index("return {fit.pose.ar()", a)
    body = replace(text[a:b], "  Image frame(l, y);", r'''  Image frame(l, y);
  if (std::getenv("POSITION_DETAIL")) {
    auto corners = frame.corners();
    size_t best = 0;
    for (auto &ref : s->spin)
      best = std::max(best,associate(ref,corners).size());
    std::fprintf(stderr,"@live %zu %zu %d %d\n",corners.size(),best,int(prior.grounded),int(std::isfinite(prior.gimbal)));
  }''')
    reasons = ['"speed"', '"light-periodic-repeat"', '"frozen"',
               's->drift > .14 ? "drift" : "no-supported-fit"', '"step-turn"', '"refind"']
    head, *pieces = body.split("return {};")
    body = head
    for reason, part in zip(reasons, pieces, strict=True):
        body += r'std::fprintf(stderr,"@exit %.17g %s\n",time,' + reason + '); return {};' + part
    body += r'''{
    const char *reason = hold ? "confirm" : confidence == 0 ? "upright" :
      s->ephemeral ? "ephemeral" : confidence > .5 ? "candidate" :
      quality * count / 50. <= .5 ? "support-quality" :
      quality * fit.cells / 8. <= .5 ? "spread-quality" :
      quality * .05 / error <= .5 ? "uncertainty-quality" : "quality";
    std::fprintf(stderr,"@exit %.17g %s %d %d %.9g %.9g\n",time,reason,count,fit.cells,quality,confidence);
  }
  '''
    return text[:a] + body + text[b:]
