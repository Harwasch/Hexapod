#include "Geometry.hpp"

using namespace vision;

namespace {
// Millimetres are never inferred from pixel offsets at an oblique angle.
// A candidate is a displacement in the measured floor coordinate system.
struct Anchor {
  V local, floor;
  int value, group;
};

struct PlaneFit {
  double x = 0, z = 0, scale = 1, angle = 0;
  Rotation turn() const { return {{0, -std::sin(angle / 2), 0}, std::cos(angle / 2)}; }
  V project(V point) const {
    return turn() * point * scale + V{x, 0, z};
  }
};

double bilinear(const Camera &k, const uint8_t *src, Pixel a) {
  int x = int(a.x), y = int(a.y);
  double dx = a.x - x, dy = a.y - y;
  auto p = src + y * k.w + x, q = p + k.w;
  return (1 - dy) * (p[0] + dx * (p[1] - p[0])) + dy * (q[0] + dx * (q[1] - q[0]));
}

struct Score {
  double cost[2]{};
  double total() const { return (cost[0] + cost[1]) * .5; }
};

struct Search {
  Camera ref;
  Pose prior;
  const uint8_t *base;
  V centre;
  double step;
  std::vector<Anchor> anchors;
  int count[2]{};

  // The four corners of the complete search box are inside the reference
  // for every retained anchor. A pinhole projection preserves convexity.
  Score evaluate(double x, double z) const {
    V delta = prior.q.inverse() * V{x, 0, z};
    double sum[2]{}, energy[2]{};
    for (auto &a : anchors) {
      V p = a.local + delta;
      double e = bilinear(ref, base, ref.project(p)) - a.value;
      e = std::clamp(e, -40., 40.);
      sum[a.group] += e;
      energy[a.group] += e * e;
    }
    Score out;
    for (int i = 0; i < 2; ++i) {
      double mean = sum[i] / count[i], bias = std::clamp(mean, -10., 10.);
      out.cost[i] = energy[i] / count[i] - 2 * mean * bias + bias * bias;
    }
    return out;
  }

  // Small scale and heading corrections are common to the entire image.
  // They cannot follow individual patches. PlaneFit the two disjoint sets
  // independently too, so a single persuasive edge cannot carry a match.
  bool refine(PlaneFit &fit, int group) const {
    double light = 0;
    for (int iteration = 0; iteration < 6; ++iteration) {
      double h[5][6]{};
      Rotation q = fit.turn();
      for (auto &a : anchors) {
        if (group >= 0 && a.group != group) continue;
        V d = q * a.floor;
        V p = prior.local(centre + d * fit.scale + V{fit.x, 0, fit.z});
        if (!(p.z > .1)) return false;
        Pixel uv = ref.project(p);
        if (!ref.inside(uv, 1)) return false;
        double e = bilinear(ref, base, uv) + light - a.value;
        double gx = bilinear(ref, base, {uv.x + .5, uv.y}) - bilinear(ref, base, {uv.x - .5, uv.y});
        double gy = bilinear(ref, base, {uv.x, uv.y + .5}) - bilinear(ref, base, {uv.x, uv.y - .5});
        V g = prior.q * (V{ref.fx * gx, ref.fy * gy,
          -(ref.fx * gx * p.x + ref.fy * gy * p.y) / p.z} * (1 / p.z));
        double jac[] = {g.x, g.z, dot(g, d), (d.x * g.z - d.z * g.x) * fit.scale, 1};
        double weight = 1 / (1 + e * e / 256);
        for (int i = 0; i < 5; ++i) {
          for (int j = 0; j < 5; ++j) h[i][j] += weight * jac[i] * jac[j];
          h[i][5] -= weight * jac[i] * e;
        }
      }
      for (int i = 0; i < 5; ++i) {
        if (!(h[i][i] > 1e-6)) return false;
        double inverse = 1 / h[i][i];
        for (int j = i; j <= 5; ++j) h[i][j] *= inverse;
        for (int r = 0; r < 5; ++r) {
          if (r == i) continue;
          double f = h[r][i];
          for (int j = i; j <= 5; ++j) h[r][j] -= f * h[i][j];
        }
      }
      fit.x += std::clamp(h[0][5], -step, step);
      fit.z += std::clamp(h[1][5], -step, step);
      fit.scale += std::clamp(h[2][5], -.005, .005);
      fit.angle += std::clamp(h[3][5], -.005, .005);
      light = std::clamp(light + h[4][5], -10., 10.);
      if (!(std::abs(fit.angle) <= .026 && std::abs(fit.scale - 1) <= .025)) return false;
    }
    return true;
  }
};
} // namespace

DTRegistration dt_pad_search(DTLens lens, DTPose pose, const uint8_t *live,
                             DTLens prior, DTPose old, const uint8_t *base,
                             DTVec centre, double width, double window) {
  Camera k(lens), ref(prior);
  Pose now(pose), before(old);
  V c = flip(centre);
  auto reject = [](int reason) {
    DTRegistration rejected{};
    rejected.rejection = reason;
    return rejected;
  };
  DTRegistration result{};
  double height = c.y - before.p.y;
  // One native reference pixel on the vertical axis. No clipping the
  // search to fit a computational budget. Reject oversized boxes intact.
  double step = height / std::max(ref.fx, ref.fy);
  if (!(step > 0 && window > 0 && window <= .4 && window / step <= 96)) return reject(11);
  int limit = int(std::ceil(window / step));
  double extent = limit * step;
  Search search{ref, before, base, c, step, {}};
  int sectors[4]{};
  double sum[2]{}, power[2]{};
  // Opposing quadrants form two independent constellations. Never
  // recruit the pad interior to estimate its own motion.
  for (int i = 0; i < 48; ++i) {
    for (int edge = 0; edge < 4; ++edge) {
      double along = width * (2 * ((i * 17) % 48 + .5) / 48 - 1);
      double across = (width + window + .018 + .026 * ((i * 7) % 4)) * (edge % 2 ? -1 : 1);
      V q = now.local(c + (edge < 2 ? V{across, 0, along} : V{along, 0, across}));
      if (!(q.z > .1)) continue;
      Pixel uv = k.project(q);
      if (!k.inside(uv, 1)) continue;
      int x = int(uv.x + .5), y = int(uv.y + .5);
      V dir = now.q * k.ray({double(x), double(y)});
      if (!(dir.y > .3)) continue;
      V floor = now.p + dir * ((c.y - now.p.y) / dir.y) - c;
      if (std::max(std::abs(floor.x), std::abs(floor.z)) <= width + window) continue;
      int sector = (floor.x > 0 ? 1 : 0) + (floor.z > 0 ? 2 : 0);
      if (sectors[sector] >= 28) continue;
      bool safe = true;
      for (double u : {-extent, extent}) for (double v : {-extent, extent}) {
        V a = before.local(c + floor + V{u, 0, v});
        if (!(a.z > .1) || !ref.inside(ref.project(a), 2)) safe = false;
      }
      if (!safe) continue;
      int g = sector == 0 || sector == 3 ? 0 : 1;
      int value = live[y * k.w + x];
      if (value < 24 || value > 231) continue;
      search.anchors.push_back({before.local(c + floor), floor, value, g});
      ++sectors[sector];
      ++search.count[g];
      sum[g] += value;
      power[g] += value * value;
    }
  }
  for (int n : sectors) if (n < 10) return reject(12);
  for (int i = 0; i < 2; ++i) {
    double mean = sum[i] / search.count[i];
    if (power[i] / search.count[i] - mean * mean < 64) return reject(13);
  }
  int n = 2 * limit + 1;
  std::vector<Score> grid(n * n);
  int winner = 0;
  for (int j = 0; j < n; ++j) for (int i = 0; i < n; ++i) {
    int index = j * n + i;
    grid[index] = search.evaluate((i - limit) * step, (j - limit) * step);
    if (grid[index].total() < grid[winner].total()) winner = index;
  }
  Score best = grid[winner];
  result.runner = 1e9;
  for (int i = 0; i < n * n; ++i) {
    int dx = i % n - winner % n, dz = i / n - winner / n;
    if (dx * dx + dz * dz < 4) continue;
    result.runner = std::min(result.runner, grid[i].total());
    for (int group = 0; group < 2; ++group)
      if (grid[i].cost[group] <= best.cost[group] * 1.10 + 4) return reject(14);
  }
  if (result.runner <= 1.5 * best.total() + 9) return reject(14);
  PlaneFit fit{(winner % n - limit) * step, (winner / n - limit) * step};
  PlaneFit initial = fit;
  if (!search.refine(fit, -1) || std::hypot(fit.x - initial.x, fit.z - initial.z) > 2 * step) return reject(15);
  PlaneFit halves[] = {fit, fit};
  if (!search.refine(halves[0], 0) || !search.refine(halves[1], 1)) return reject(16);
  double disagreement = 0;
  for (double x : {-width, width}) for (double z : {-width, width}) {
    V p{x, 0, z};
    disagreement = std::max(disagreement, norm(halves[0].project(p) - halves[1].project(p)));
  }
  if (!(disagreement <= 1.5 * step)) return reject(16);
  Pose corrected;
  corrected.q = fit.turn() * now.q;
  corrected.p = c + fit.project(now.p - c);
  if (!(norm(corrected.p - now.p) <= window)) return reject(15);
  result.error = 2 * step + disagreement;
  if (!(result.error <= .04)) return reject(16);
  // A good geometric solution also needs independently agreeing luma.
  std::array<std::vector<double>, 4> differences;
  for (auto &a : search.anchors) {
    V mapped = fit.project(a.floor);
    if (std::max(std::abs(mapped.x), std::abs(mapped.z)) <= width + result.error) return reject(12);
    V p = before.local(c + mapped);
    if (!(p.z > .1)) return reject(12);
    Pixel uv = ref.project(p);
    if (!ref.inside(uv, 0)) return reject(12);
    int sector = (a.floor.x > 0 ? 1 : 0) + (a.floor.z > 0 ? 2 : 0);
    differences[sector].push_back(a.value - bilinear(ref, base, uv));
  }
  for (int i = 0; i < 4; ++i) {
    auto &d = differences[i];
    auto mid = d.begin() + d.size() / 2;
    std::nth_element(d.begin(), mid, d.end());
    if (std::abs(*mid) > 10) return reject(17);
    result.light[i] = *mid;
  }
  result.pose = corrected.ar();
  result.offset = flip(corrected.p - now.p);
  result.angle = fit.angle;
  result.scale = fit.scale;
  result.best = best.total();
  return result;
}
