#include "Geometry.hpp"

using namespace vision;

namespace {
double sample(const uint8_t *image, int w, Pixel p) {
  int x = int(p.x), y = int(p.y);
  double dx = p.x - x, dy = p.y - y;
  auto a = image + y * w + x, b = a + w;
  return (1 - dy) * (a[0] + dx * (a[1] - a[0])) + dy * (b[0] + dx * (b[1] - b[0]));
}
} // namespace

// All inputs checked by LandingCheck. Project a single plane into the native
// grid. Fit just one translation to the entire view, never a warp per tile.
// A runner-up outside the interpolation neighbourhood vetoes registration.
DTGround dt_ground(DTLens lens, DTPose pose, const uint8_t *live, DTLens prior, DTPose old,
                   const uint8_t *base, DTLens grid, const float *ranges, double bound,
                   double relative, DTVec centre, double width, double vertical, double window,
                   DTVec origin, int side, double step, const double *intervals, uint8_t *registered) {
  Camera k(lens), ref(prior), depth(grid);
  Pose now(pose), before(old);
  V c = flip(centre);
  DTGround result{};
  int l = k.w, r = 0, t = k.h, b = 0;
  for (double x : {-width, width})
    for (double z : {-width, width})
      for (double y : {-vertical, vertical}) {
        V q = now.local(c + V{x, y, z});
        if (!(q.z > .1)) return {};
        auto pixel = k.project(q);
        if (!k.inside(pixel, 1)) return {};
        int u = int(pixel.x + .5), v = int(pixel.y + .5);
        l = std::min(l, u);
        r = std::max(r, u);
        t = std::min(t, v);
        b = std::max(b, v);
      }
  int w = r - l + 1, h = b - t + 1;
  if (w < 32 || h < 32 || w * h > 110000) return {};
  // Homogeneous coordinates for the fixed floor. The old depth test
  // must accompany every pixel, including any registration correction.
  auto warp = [&](double x, double y) {
    V v = now.q * k.ray({x, y});
    return before.local(now.p) * v.y + before.q.inverse() * v * (c.y - now.p.y);
  };
  V start = warp(l, t), dx = warp(l + 1, t) - start, dy = warp(l, t + 1) - start;
  double height = c.y - before.p.y;
  if (!(height > .1)) return {};
  double radius = window * std::max(ref.fx, ref.fy) / height;
  if (!(radius > 0 && radius <= 24)) return {};
  int limit = int(std::ceil(radius));
  struct Anchor { Pixel p; int value; };
  std::array<Anchor, 144> anchors;
  for (int i = 0; i < 144; ++i) {
    int x = (2 * (i % 12) + 1) * w / 24, y = (2 * (i / 12) + 1) * h / 24;
    V v = start + dx * x + dy * y;
    if (!(v.z > .05)) return {};
    Pixel a = ref.project(v);
    if (!ref.inside(a, limit + 1)) return {};
    anchors[i] = {a, live[(t + y) * k.w + l + x]};
  }
  auto score = [&](double u, double v) {
    double sum = 0;
    for (auto &a : anchors) {
      double e = sample(base, ref.w, {a.p.x + u, a.p.y + v}) - a.value;
      sum += std::min(1600., e * e);
    }
    return sum / anchors.size();
  };
  double best = 1e9, u = 0, v = 0;
  double costs[49][49];
  for (int j = -limit; j <= limit; ++j)
    for (int i = -limit; i <= limit; ++i) {
      double s = costs[j + limit][i + limit] = score(i, j);
      if (s < best) { best = s; u = i; v = j; }
    }
  for (double step : {.5, .25, .125}) {
    double a = u, d = v;
    for (int j = -1; j <= 1; ++j)
      for (int i = -1; i <= 1; ++i) {
        double s = score(a + step * i, d + step * j);
        if (s < best) { best = s; u = a + step * i; v = d + step * j; }
      }
  }
  if (std::hypot(u, v) > radius) return {};
  for (int j = -limit; j <= limit; ++j)
    for (int i = -limit; i <= limit; ++i)
      if ((i-u)*(i-u) + (j-v)*(j-v) >= 4 && costs[j + limit][i + limit] <= 1.5 * best + 9)
        return {};
  result = {l, t, r, b, 0, std::hypot(u, v)};
  double energy = 0;
  bool exposed = true;
  for (int y = 0; y < h; ++y) {
    V ray = start + dy * y;
    for (int x = 0; x < w; ++x, ray = ray + dx) {
      if (!(ray.z > .05)) return {};
      Pixel a = ref.project(ray);
      a.x += u;
      a.y += v;
      if (!ref.inside(a, 0)) return {};
      V direction = ref.ray(a);
      double down = (before.q * direction).y;
      if (!(down > .3)) return {};
      Pixel g = depth.project(direction);
      if (!(g.x >= -.5 && g.y >= -.5 && g.x < depth.w - .5 && g.y < depth.h - .5)) return {};
      int gx = int(g.x + .5), gy = int(g.y + .5);
      if (side) {
        // A separately measured world grid. Each contributing cell has
        // direct returns at two or more distinct spin exposures.
        V offset = flip(before.world(direction * (height / down))) - origin;
        double tx = offset.x / step, tz = offset.z / step;
        if (!(tx >= 0 && tx < side && tz >= 0 && tz < side)) return {};
        int cell = 2 * (int(tz) * side + int(tx));
        if (!(intervals[cell] >= centre.y - .05 && intervals[cell + 1] <= centre.y + .05))
          return {};
      } else {
        double z = ranges[gy * depth.w + gx];
        double cellDown = (before.q * depth.ray({double(gx), double(gy)})).y;
        if (!(z > 0 && std::abs(z * cellDown - height) + bound + 3 * relative * z <= .05))
          return {};
      }
      int index = (y + t) * k.w + x + l;
      int predicted = int(sample(base, ref.w, a) + .5);
      registered[index] = uint8_t(predicted);
      int value = live[index], e = value - predicted;
      if (std::min(predicted, value) < 24 || std::max(predicted, value) > 231) exposed = false;
      energy += e * e;
      result.peak = std::max(result.peak, double(std::abs(e)));
    }
  }
  result.rms = std::sqrt(energy / (w * h));
  // Overlap the final strip. Require independent texture in both axes
  // and agreement in every block. No exposure fit to a changed object.
  bool detail = true;
  for (int row = 0; row < h; row += 10)
    for (int col = 0; col < w; col += 10) {
      int index = (t + std::min(row, h - 10)) * k.w + l + std::min(col, w - 10);
      int block = 0, gx = 0, gy = 0, rx = 0, ry = 0;
      for (int j = 0; j < 10; ++j)
        for (int i = 0; i < 10; ++i) {
          int a = index + j * k.w + i;
          int e = live[a] - registered[a];
          block += e * e;
          int b = a + (i == 9 ? -1 : 1), c = a + (j == 9 ? -k.w : k.w);
          gx += std::abs(live[a] - live[b]);
          gy += std::abs(live[a] - live[c]);
          rx += std::abs(registered[a] - registered[b]);
          ry += std::abs(registered[a] - registered[c]);
        }
      result.worstBlock = std::max(result.worstBlock, std::sqrt(block / 100.));
      if (std::min({rx, ry, gx, gy}) < 400) detail = false;
    }
  // A thin wire or transparent rim can leave the RMS low while shifting
  // several neighbouring codes in the same direction. Check every 5x5
  // centre, including changes that straddle a block boundary.
  std::vector<int> columns(w);
  int maximum = 0;
  for (int y = t; y <= b; ++y) {
    int sum = 0;
    for (int x = 0; x < w; ++x) {
      int i = y * k.w + l + x;
      columns[x] += live[i] - registered[i];
      if (y >= t + 5) columns[x] -= live[i - 5 * k.w] - registered[i - 5 * k.w];
      sum += columns[x];
      if (x >= 5) sum -= columns[x - 5];
      if (x >= 4 && y >= t + 4) maximum = std::max(maximum, std::abs(sum));
    }
  }
  result.bias = maximum / 25.;
  result.matched = exposed && detail && result.rms <= 8 && result.worstBlock <= 12 &&
                   result.peak <= 36 && result.bias <= 5;
  return result;
}
