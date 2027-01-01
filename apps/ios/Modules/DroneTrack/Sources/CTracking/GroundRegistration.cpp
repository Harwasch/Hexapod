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

// Registration is fixed before testing the footprint. Each scanline
// includes every pixel intersected by the projected uncertainty prism.
DTGround dt_ground(DTLens lens, DTPose pose, const uint8_t *live, DTLens prior, DTPose old,
                   const uint8_t *base, DTLens grid, const float *ranges, double bound,
                   double relative, DTVec centre, double width, double vertical,
                   DTRegistration match, const int32_t *edges,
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
  for (int y = 0; y < k.h; ++y) {
    if (edges[2 * y] < 0) continue;
    l = std::min(l, edges[2 * y]);
    r = std::max(r, edges[2 * y + 1]);
    t = std::min(t, y);
    b = y;
  }
  auto inside = [&](int x, int y) {
    return y >= t && y <= b && x >= edges[2*y] && x <= edges[2*y+1];
  };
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
  double average = 0, low = 256, high = -256;
  for (double a : match.light) {
    low = std::min(low, a);
    high = std::max(high, a);
    average += .25 * a;
  }
  if (high - low > 4 || std::abs(average) < 3) {
    for (double &a : match.light) a = 0;
  }
  result = {l, t, r, b, 0, norm(match.offset)};
  int pixels = 0;
  // Preserve the largest chroma difference per pixel for otherwise
  // featureless regions. RGB comes from the decoder, never its input.
  std::vector<uint8_t> chroma(colour ? w * h : 0);
  double energy = 0;
  bool exposed = true;
  for (int y = 0; y < h; ++y) {
    int first = edges[2 * (t + y)] - l, last = edges[2 * (t + y) + 1] - l;
    V ray = start + dy * y + dx * first;
    pixels += last - first + 1;
    for (int x = first; x <= last; ++x, ray = ray + dx) {
      if (!(ray.z > .05)) return veto(5);
      V liveRay = now.q * k.ray({double(l + x), double(t + y)});
      if (!(liveRay.y > .3)) return veto(5);
      V point = now.p + liveRay * ((c.y - now.p.y) / liveRay.y) - c;
      Pixel a = ref.project(ray);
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
      double u = std::clamp(.5 + .5 * point.x / width, 0., 1.);
      double v = std::clamp(.5 + .5 * point.z / width, 0., 1.);
      double adjustment = (1-v)*((1-u)*match.light[0]+u*match.light[1])
                        + v*((1-u)*match.light[2]+u*match.light[3]);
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
  if (pixels < 1024) return veto(1);
  result.rms = std::sqrt(energy / pixels);
  // Overlap the final strip. Require independent texture in both axes
  // and agreement in every block. No exposure fit to a changed object.
  bool detail = true;
  for (int row = 0; row < h; row += 10)
    for (int col = 0; col < w; col += 10) {
      int index = (t + std::min(row, h - 10)) * k.w + l + std::min(col, w - 10);
      int n = 0, peak = 0, colourPeak = 0, edge = 0;
      int block = 0, gx = 0, gy = 0, rx = 0, ry = 0;
      for (int j = 0; j < 10; ++j)
        for (int i = 0; i < 10; ++i) {
          int a = index + j * k.w + i;
          if (!inside(a % k.w, a / k.w)) continue;
          ++n;
          int e = live[a] - registered[a];
          block += e * e;
          peak = std::max(peak, std::abs(e));
          if (colour) colourPeak = std::max(colourPeak, int(chroma[(a / k.w - t) * w + a % k.w - l]));
          int b = a + (i == 9 ? -1 : 1), c = a + (j == 9 ? -k.w : k.w);
          if (!inside(b % k.w, b / k.w)) b = a;
          if (!inside(c % k.w, c / k.w)) c = a;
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
      if (n == 0) continue;
      result.worstBlock = std::max(result.worstBlock, std::sqrt(double(block) / n));
      if (n >= 50 && std::min({rx, ry, gx, gy}) < 4 * n) {
        // A plain interior supplies only negative contrast evidence. It
        // needs an independently located perimeter, decoded colour, and
        // stricter residuals than a detailed patch. A newly visible edge
        // or the disappearance of texture also vetoes the patch.
        if (!colour || colourPeak > 18 || edge > 24 || peak > 28 || block > 81 * n ||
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
        if (inside(l + x, y)) columns[x] += live[i] - registered[i];
        if (inside(l + x, y - span)) columns[x] -= live[i - span * k.w] - registered[i - span * k.w];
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
        bool covered = true;
        for (int row = y - 4; row <= y + 19; ++row)
          if (!inside(x - 4, row) || !inside(x + 19, row)) covered = false;
        if (!covered) continue;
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
            if (!inside(i % k.w, i / k.w)) continue;
            int a = live[i] - registered[i];
            if (std::abs(a) < 8) continue;
            int sum = a, count = 1;
            for (int j = 1; j < 6; ++j) {
              int p = i + j * stride;
              if (!inside(p % k.w, p / k.w)) { count = 0; break; }
              int e = live[p] - registered[p];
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
