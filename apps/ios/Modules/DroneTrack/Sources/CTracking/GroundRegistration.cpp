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
// grid. Fit a global translation plus bounded shear from the surrounding floor.
// A runner-up outside the interpolation neighbourhood vetoes registration.
DTGround dt_ground(DTLens lens, DTPose pose, const uint8_t *live, DTLens prior, DTPose old,
                   const uint8_t *base, DTLens grid, const float *ranges, double bound,
                   double relative, DTVec centre, double width, double vertical, double window,
                   DTVec origin, int side, double step, const double *intervals, uint8_t *registered,
                   const uint8_t *rgb, const uint8_t *priorRGB, int colour) {
  Camera k(lens), ref(prior), depth(grid);
  Pose now(pose), before(old);
  V c = flip(centre);
  DTGround result{};
  auto veto = [](int reason) {
    DTGround rejected{};
    rejected.failure = reason;
    return rejected;
  };
  // Sampling screen for a 2 mm line at the pad centre. Use the
  // foreshortened axis of the floor, not the horizontal image width.
  // This is a veto only. A larger projection still may be invisible.
  double scale = std::min(k.fx, k.fy) * (c.y - now.p.y) / (norm(c - now.p) * now.local(c).z);
  if (!(scale * .002 >= .15)) return veto(1);
  int l = k.w, r = 0, t = k.h, b = 0;
  for (double x : {-width, width})
    for (double z : {-width, width})
      for (double y : {-vertical, vertical}) {
        V q = now.local(c + V{x, y, z});
        if (!(q.z > .1)) return veto(2);
        auto pixel = k.project(q);
        if (!k.inside(pixel, 1)) return veto(2);
        int u = int(pixel.x + .5), v = int(pixel.y + .5);
        l = std::min(l, u);
        r = std::max(r, u);
        t = std::min(t, v);
        b = std::max(b, v);
      }
  int w = r - l + 1, h = b - t + 1;
  if (w < 32 || h < 32 || w * h > 110000) return veto(1);
  // Homogeneous coordinates for the fixed floor. The old depth test
  // must accompany every pixel, including any registration correction.
  auto warp = [&](double x, double y) {
    V v = now.q * k.ray({x, y});
    return before.local(now.p) * v.y + before.q.inverse() * v * (c.y - now.p.y);
  };
  V start = warp(l, t), dx = warp(l + 1, t) - start, dy = warp(l, t + 1) - start;
  double height = c.y - before.p.y;
  if (!(height > .1)) return veto(3);
  double radius = window * std::max(ref.fx, ref.fy) / height;
  if (!(radius > 0 && radius <= 24)) return veto(4);
  int limit = int(std::ceil(radius));
  // Correspondences come only from the ground outside the swept square.
  // Sample four strips in world space, then snap to native pixel centres.
  // Check again at both height limits after snapping. No live pixel from
  // the footprint can lower the alignment cost.
  struct Anchor { Pixel p; int value; int edge; };
  std::vector<Anchor> anchors;
  std::array<int, 4> counts{};
  anchors.reserve(192);
  for (int edge = 0; edge < 4; ++edge) {
    for (int i = 0; i < 48; ++i) {
      double along = width * (2 * (i + .5) / 48 - 1);
      double across = (width + window + .025 + .035 * ((i * 7) % 5)) * (edge % 2 ? -1 : 1);
      V q = now.local(c + (edge < 2 ? V{across, 0, along} : V{along, 0, across}));
      if (!(q.z > .1)) continue;
      Pixel pixel = k.project(q);
      if (!k.inside(pixel, 1)) continue;
      int x = int(pixel.x + .5), y = int(pixel.y + .5);
      V direction = now.q * k.ray({double(x), double(y)});
      if (!(direction.y > .3)) continue;
      V ground = now.p + direction * ((c.y - now.p.y) / direction.y) - c;
      double outside = edge < 2 ? ground.x : ground.z;
      double slope = edge < 2 ? direction.x : direction.z;
      if (std::abs(outside) <= width + std::abs(slope) * vertical / direction.y) continue;
      V v = warp(x, y);
      if (!(v.z > .05)) continue;
      Pixel a = ref.project(v);
      if (!ref.inside(a, limit + 1)) continue;
      anchors.push_back({a, live[y * k.w + x], edge});
      ++counts[edge];
    }
  }
  int supported = 0;
  for (int n : counts) supported += n >= 12;
  if (supported < 3 || anchors.size() < 64) return veto(5);
  auto score = [&](double u, double v, int edge = -1) {
    double sum = 0, signedSum = 0;
    for (auto &a : anchors) {
      if (edge >= 0 && a.edge != edge) continue;
      double e = sample(base, ref.w, {a.p.x + u, a.p.y + v}) - a.value;
      sum += std::min(1600., e * e);
      signedSum += std::clamp(e, -40., 40.);
    }
    // A uniform lamp shift must not give a nearby repeated pattern a
    // competitive alignment score. Remove only a bounded common offset.
    double n = edge < 0 ? anchors.size() : counts[edge];
    double bias = std::clamp(signedSum / n, -10., 10.);
    return (sum - 2 * bias * signedSum) / n + bias * bias;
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
  if (std::hypot(u, v) > radius) return veto(4);
  for (int j = -limit; j <= limit; ++j)
    for (int i = -limit; i <= limit; ++i)
      if ((i-u)*(i-u) + (j-v)*(j-v) >= 4 && costs[j + limit][i + limit] <= 1.5 * best + 9)
        return veto(4);
  // Local corrections form one small affine adjustment of the plane
  // projection. Opposite edges determine differential scale and shear.
  // The anchor search never sees the residuals used for object detection.
  std::array<Pixel, 4> shift{};
  double mean = 0, square = 0;
  for (auto &a : anchors) {
    mean += a.value;
    square += a.value * a.value;
  }
  mean /= anchors.size();
  if (square / anchors.size() - mean * mean < 64) return veto(7);
  for (int edge = 0; edge < 4; ++edge) {
    if (counts[edge] < 12) continue;
    double cost = score(u, v, edge);
    for (int j = -2; j <= 2; ++j)
      for (int i = -2; i <= 2; ++i) {
        double x = u + i * .25, y = v + j * .25;
        if (std::hypot(x, y) > radius) continue;
        double local = score(x, y, edge);
        if (local + 1 < cost) {
          cost = local;
          shift[edge] = {i * .25, j * .25};
        }
      }
  }
  auto correct = [&](Pixel p, double x, double z) {
    double sx = .5 * std::clamp(x / width, -1., 1.);
    double sz = .5 * std::clamp(z / width, -1., 1.);
    double du = u + sx * (shift[0].x - shift[1].x) + sz * (shift[2].x - shift[3].x);
    double dv = v + sx * (shift[0].y - shift[1].y) + sz * (shift[2].y - shift[3].y);
    if (du * du + dv * dv > radius * radius) return Pixel{-1, -1};
    return Pixel{p.x + du, p.y + dv};
  };
  // Fit low-frequency illumination outside the landing area. Do not
  // subtract the observed mean inside a patch: that would erase paper.
  std::array<double, 4> light{};
  double low = 256, high = -256, average = 0;
  for (int edge = 0; edge < 4; ++edge) {
    if (counts[edge] < 12) continue;
    std::vector<double> bias;
    for (const auto &a : anchors) {
      if (a.edge != edge) continue;
      Pixel p{a.p.x + u + shift[edge].x, a.p.y + v + shift[edge].y};
      bias.push_back(a.value - sample(base, ref.w, p));
    }
    auto mid = bias.begin() + bias.size() / 2;
    std::nth_element(bias.begin(), mid, bias.end());
    light[edge] = *mid;
    low = std::min(low, *mid);
    high = std::max(high, *mid);
    average += *mid / supported;
  }
  if (std::abs(average) > 10) return veto(6);
  // A 5.5% lamp change at luma 120 is about seven codes. Restrict
  // compensation to consistent light shifts above the codec noise.
  if (high - low > 4 || std::abs(average) < 3) {
    average = 0;
    light.fill(0);
  }
  for (int edge = 0; edge < 4; ++edge)
    if (counts[edge] < 12) light[edge] = average;
  result = {l, t, r, b, 0, std::hypot(u, v)};
  // Preserve the largest chroma difference per pixel for otherwise
  // featureless regions. RGB comes from the decoder, never its input.
  std::vector<uint8_t> chroma(colour ? w * h : 0);
  double energy = 0;
  bool exposed = true;
  for (int y = 0; y < h; ++y) {
    V ray = start + dy * y;
    for (int x = 0; x < w; ++x, ray = ray + dx) {
      if (!(ray.z > .05)) return veto(5);
      V liveRay = now.q * k.ray({double(l + x), double(t + y)});
      if (!(liveRay.y > .3)) return veto(5);
      V point = now.p + liveRay * ((c.y - now.p.y) / liveRay.y) - c;
      Pixel a = correct(ref.project(ray), point.x, point.z);
      if (!ref.inside(a, 0)) return veto(5);
      V direction = ref.ray(a);
      double down = (before.q * direction).y;
      if (!(down > .3)) return veto(5);
      Pixel g = depth.project(direction);
      if (!(g.x >= -.5 && g.y >= -.5 && g.x < depth.w - .5 && g.y < depth.h - .5)) return veto(3);
      int gx = int(g.x + .5), gy = int(g.y + .5);
      if (side) {
        // A separately measured world grid. Each contributing cell has
        // direct returns at two or more distinct spin exposures.
        V offset = flip(before.world(direction * (height / down))) - origin;
        double tx = offset.x / step, tz = offset.z / step;
        if (!(tx >= 0 && tx < side && tz >= 0 && tz < side)) return veto(3);
        int cell = 2 * (int(tz) * side + int(tx));
        if (!(intervals[cell] >= centre.y - .05 && intervals[cell + 1] <= centre.y + .05))
          return veto(3);
      } else {
        double z = ranges[gy * depth.w + gx];
        double cellDown = (before.q * depth.ray({double(gx), double(gy)})).y;
        if (!(z > 0 && std::abs(z * cellDown - height) + bound + 3 * relative * z <= .05))
          return veto(3);
      }
      int index = (y + t) * k.w + x + l;
      double priorValue = sample(base, ref.w, a);
      if (priorValue < 24 || priorValue > 231) exposed = false;
      double adjustment = average + .5 * (light[0] - light[1]) * std::clamp(point.x / width, -1., 1.)
        + .5 * (light[2] - light[3]) * std::clamp(point.z / width, -1., 1.);
      int predicted = int(priorValue + std::clamp(adjustment, -10., 10.) + .5);
      if (colour) {
        int old = 3 * (int(a.y + .5) * ref.w + int(a.x + .5));
        int change = 0;
        for (int channel : {0, 2}) {
          int here = int(rgb[3 * index + channel]) - rgb[3 * index + 1];
          int there = int(priorRGB[old + channel]) - priorRGB[old + 1];
          change = std::max(change, std::abs(here - there));
        }
        chroma[y * w + x] = uint8_t(std::min(change, 255));
      }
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
      int peak = 0, colourPeak = 0, edge = 0;
      int block = 0, gx = 0, gy = 0, rx = 0, ry = 0;
      for (int j = 0; j < 10; ++j)
        for (int i = 0; i < 10; ++i) {
          int a = index + j * k.w + i;
          int e = live[a] - registered[a];
          block += e * e;
          peak = std::max(peak, std::abs(e));
          if (colour) colourPeak = std::max(colourPeak, int(chroma[(a / k.w - t) * w + a % k.w - l]));
          int b = a + (i == 9 ? -1 : 1), c = a + (j == 9 ? -k.w : k.w);
          for (int other : {b, c}) {
            int before = std::abs(registered[a] - registered[other]);
            int after = std::abs(live[a] - live[other]);
            edge = std::max(edge, std::abs(before - after));
          }
          gx += std::abs(live[a] - live[b]);
          gy += std::abs(live[a] - live[c]);
          rx += std::abs(registered[a] - registered[b]);
          ry += std::abs(registered[a] - registered[c]);
        }
      result.worstBlock = std::max(result.worstBlock, std::sqrt(block / 100.));
      if (std::min({rx, ry, gx, gy}) < 400) {
        // A plain interior supplies only negative contrast evidence. It
        // needs an independently located perimeter, decoded colour, and
        // stricter residuals than a detailed patch. A newly visible edge
        // or the disappearance of texture also vetoes the patch.
        if (!colour || colourPeak > 18 || edge > 24 || peak > 28 || block > 8100 ||
            gx * 2 + 150 < rx || gy * 2 + 150 < ry || rx * 2 + 150 < gx || ry * 2 + 150 < gy) detail = false;
      }
    }
  // A thin wire or transparent rim can leave the RMS low while shifting
  // several neighbouring codes in the same direction. Check every 5x5
  // centre, including changes that straddle a block boundary.
  auto maxBias = [&](int span) {
    std::vector<int> columns(w);
    int maximum = 0;
    for (int y = t; y <= b; ++y) {
      int sum = 0;
      for (int x = 0; x < w; ++x) {
        int i = y * k.w + l + x;
        columns[x] += live[i] - registered[i];
        if (y >= t + span) columns[x] -= live[i - span * k.w] - registered[i - span * k.w];
        sum += columns[x];
        if (x >= span) sum -= columns[x - span];
        if (x >= span - 1 && y >= t + span - 1) maximum = std::max(maximum, std::abs(sum));
      }
    }
    return double(maximum) / (span * span);
  };
  result.bias = maxBias(5);
  result.broadBias = maxBias(11);
  // At long range the 2 mm wire overlaps clean-frame residuals. Keep
  // the tighter peak and small-area veto there. See GROUND.md.
  bool near = c.y - now.p.y + vertical <= 1.5 && std::min(k.fx, k.fy) >= 240;
  result.matched = exposed && detail && result.rms <= 8 && result.worstBlock <= 12 &&
                   result.peak <= (near ? 44 : 36) && result.bias <= (near ? 9 : 5) &&
                   result.broadBias <= 3.2;
  if (!result.matched) {
    if (!exposed) result.failure = 6;
    else if (!detail) result.failure = 7;
    else result.failure = 8;
  }
  // Check short, same-sign runs in eight directions. A cable can be
  // narrower than the square windows. Require many individually unusual
  // samples so a single hot pixel cannot dominate this statistic.
  if (result.matched) {
    // An almost periodic rug may move one period while leaving small
    // residuals. Veto if a displaced interior patch explains the actual
    // pixels substantially better. Never accept the alternative warp.
    for (int y = t + 4; y + 16 <= b - 3; y += 12) {
      for (int x = l + 4; x + 16 <= r - 3; x += 12) {
        auto energyAt = [&](int offset) {
          int total = 0;
          for (int j = 0; j < 16; j += 2) {
            for (int i = 0; i < 16; i += 2) {
              int p = (y + j) * k.w + x + i;
              int delta = live[p] - registered[p + offset];
              total += delta * delta;
            }
          }
          return total;
        };
        int original = energyAt(0);
        if (original < 64 * 9) continue;
        for (int stride : {1, k.w})
          for (int d : {-4, -3, -2, -1, 1, 2, 3, 4})
            if (energyAt(stride * d) * 3 < original) {
              result.failure = 10;
              result.matched = 0;
              return result;
            }
      }
    }
    for (int axis : {0, 1}) {
      int rows = axis ? w : h, cols = axis ? h : w;
      int sx = axis ? k.w : 1, sy = axis ? 1 : k.w;
      for (int slope = -2; slope <= 1; ++slope) {
        int stride = sx * 2 + sy * slope;
        int first = std::max(0, -5 * slope), end = rows - std::max(0, 5 * slope);
        for (int row = first; row < end; ++row) {
          int start = t * k.w + l + row * sy;
          for (int col = 0; col + 10 < cols; ++col) {
            int i = start + col * sx;
            int a = live[i] - registered[i];
            if (std::abs(a) < 8) continue;
            int sum = a, count = 1;
            for (int j = 1; j < 6; ++j) {
              int e = live[i + j * stride] - registered[i + j * stride];
              sum += e;
              count += a > 0 ? e >= 8 : e <= -8;
            }
            if (count >= 5 && std::abs(sum) >= 90) {
              result.matched = 0;
              result.failure = 9;
              return result;
            }
          }
        }
      }
    }
  }
  return result;
}
