#include "Chain.hpp"
using namespace vision;

// Rotation-only test. Estimate the common angular correction from matched
// rays, then measure support across the image. No ray here has a range.
int dt_rotation(DTLens l, const uint8_t *before, const uint8_t *after, double yaw, double start,
                double end) {
  Image a(l, before), b(l, after);
  uint64_t light = 0, change = 0;
  for (size_t i = 0; i < b.pixels.size(); ++i) {
    light += b.pixels[i];
    change += std::abs(b.pixels[i] - a.pixels[i]);
  }
  if (change * 4 < b.pixels.size() || light < 26 * b.pixels.size() || b.periodic())
    return 0;
  auto rotation = [&](double x, double y) {
    return tilt(-y) * Rotation{{0, -std::sin(x / 2), 0}, std::cos(x / 2)} * tilt(start);
  };
  auto grid = sites(a, 16, 10);
  auto verify = [&](Rotation q) {
    struct Pair {
      V ray;
      Pixel pixel;
    };
    std::vector<Pair> pairs;
    V delta{};
    int tried = 0;
    for (auto u : grid) {
      auto ray = q * a.k.ray(u);
      if (ray.z < .4)
        continue;
      auto p = b.k.project(ray);
      if (!b.k.inside(p, 20))
        continue;
      ++tried;
      if (!Patch(a, u).find(b, p, 12, .84))
        continue;
      V target = b.k.ray(p);
      delta = delta + cross(ray, target) * (1 / (norm(ray) * norm(target)));
      pairs.push_back({ray, p});
    }
    if (pairs.size() < 18)
      return 0;
    Rotation correction = Rotation{delta * (.5 / pairs.size()), 1} * Rotation{};
    unsigned mask = 0;
    int agree = 0;
    for (auto &m : pairs) {
      if (b.k.project(correction * m.ray).squared(m.pixel) > 9)
        continue;
      ++agree;
      mask |= 1u << (int(4 * m.pixel.x / b.k.w) + 4 * int(3 * m.pixel.y / b.k.h));
    }
    return int(agree >= 18 && 3 * agree >= tried && __builtin_popcount(mask) >= 5);
  };
  if (verify(rotation(yaw, end)))
    return 1;
  // A single delayed gimbal packet can miss the local search window
  // entirely. Find a common angular displacement, never a translation.
  // Recheck it on the full grid with the same residual and spread gates.
  std::vector<std::pair<V, Patch>> samples;
  for (size_t i = 0; i < grid.size(); i += 4) {
    Patch p(a, grid[i]);
    if (p.energy >= 1600)
      samples.emplace_back(a.k.ray(grid[i]), p);
  }
  if (samples.size() < 12)
    return 0;
  Rotation candidate;
  double best = 0;
  for (int j = -10; j <= 10; j++)
    for (int i = -4; i <= 4; i++) {
      auto q = rotation(yaw + .016 * i, end + .016 * j);
      double score = 0;
      for (auto &s : samples) {
        V v = q * s.first;
        if (v.z <= .4)
          continue;
        auto p = b.k.project(v);
        if (b.k.inside(p, 8))
          score += std::max(0., s.second.at(b, int(p.x + .5), int(p.y + .5)) - .45);
      }
      if (score > best) {
        best = score;
        candidate = q;
      }
    }
  return best > 0 && verify(candidate);
}
