#!/usr/bin/env bash
# Offline bench only. Use the THIN renderer and the newer stereo implementation.
set -euo pipefail
work=$(mktemp -d "${TMPDIR:-/tmp}/closer.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
git archive 165ab6ec4:apps/ios/Modules/DroneTrack/Sources/CTracking | tar -x -C "$work"
git show ded6082d5:tools/live/thin/camera.cpp | sed '/^void trial(/,$d' > "$work/test.cpp"
cat >> "$work/test.cpp" <<'CPP'
// Same blur, noise and phase sweep. Translate across the feature, holding
// orientation. No LiDAR input. Count each three-picture trial once.
void test(Item item, double d, double step) {
  int visible = 0, measured = 0, total = 0;
  for (int phase = 0; phase < 8; ++phase) {
    double x = ((phase + .5) / 8 - .5) * d * W / (24 * F);
    double y = (((3 * phase + 2) % 8 + .5) / 8 - .5) * d * H / (24 * F);
    for (int shade : {0, 10, 165}) {
      if (item >= Empty && shade) continue;
      Window window;
      int seen = 0;
      bool hit = false;
      for (int n = 0; n < 3; ++n) {
        double t = (n - 1) * step / 2;
        Scene sc{item, d, x + (item == Shelf ? 0 : t), y + (item == Shelf ? t : 0),
                 0, shade, 0, mix(41 + 3 * phase + n)};
        seen += profile(sc) >= 9;
        Output frame;
        Pose pose;
        pose.p = {sc.dx + ((phase + n) % 5 - 2) * .0004, sc.dy, -d};
        pose.q = {{0, 0, 0}, 1};
        Observation now{picture(sc, frame), pose, {}, 10 + .4 * n};
        float depths[64 * 36] = {};
        double error = window.measure(now, depths, 64, 36, .01);
        window.append(now);
        if (!(error > 0 && error <= .25)) continue;
        for (int k = 0; k < 64 * 36; ++k) {
          if (!(depths[k] > 0)) continue;
          double u = (k % 64 + .5) * W / 64, v = (k / 64 + .5) * H / 36;
          auto p = pose.world(V{(u - W / 2) / F, (v - H / 2) / F, 1} * depths[k]);
          if ((item == Empty || sc.inside(sc.column(u), v)) &&
              std::abs(p.x) < .08 && std::abs(p.y) < .08 && std::abs(p.z) < .08)
            hit = true;
        }
      }
      visible += seen >= 2;
      measured += hit;
      ++total;
    }
  }
  std::printf("closer %d %.2f %.2f %d %d %d\n", item, d, step, total, visible, measured);
}
} // namespace
int main() {
  for (Item item : {Leg, Shelf, Thick, Thin, Board, Empty})
    for (double d : {.2, .25, .4, .5, .8, 1., 2., 3.})
      for (double step : {.12, .24})
        if (d >= .4 || step < .2) test(item, d, step);
}
CPP
clang++ -std=c++17 -O3 -I"$work" -I"$work/include" "$work/test.cpp" -o "$work/test"
"$work/test"
