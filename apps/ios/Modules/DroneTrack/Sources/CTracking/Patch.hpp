#pragma once
#include "Features.hpp"

namespace vision {
// Zero-mean normalized correlation on a 13 px footprint. Integer candidate
// sampling keeps epipolar search cheap. Reject low contrast on either side.
struct Patch {
  int values[49], sum = 0;
  double energy = 0;
  Patch(const Image &image, Pixel p, double scale = 1) {
    if (!image.k.inside(p, int(std::ceil(scale * 6))))
      return;
    int n = 0, ss = 0;
    for (int j = -3; j <= 3; j++)
      for (int i = -3; i <= 3; i++) {
        int v = int(image.sample(p.x + i * 2 * scale, p.y + j * 2 * scale) + 0.5);
        values[n++] = v;
        sum += v;
        ss += v * v;
      }
    energy = ss - sum * sum / 49.;
  }
  double at(const Image &image, int x, int y) const {
    int s = 0, ss = 0, xy = 0, n = 0;
    int w = image.k.w;
    auto p = image.pixels.data() + w * (y - 6) + x - 6;
    for (int j = 0; j < 7; j++) {
      for (int i = 0; i < 7; i++) {
        int v = p[j * 2 * w + i * 2];
        s += v;
        ss += v * v;
        xy += v * values[n++];
      }
    }
    double var = ss - s * s / 49.;
    return var < 1200 ? 0 : (xy - s * sum / 49.) / std::sqrt(energy * var);
  }
  static double peak(double a, double b, double c) {
    if (b <= a || b <= c)
      return 0;
    return (a - c) * 0.5 / (a + c - 2 * b);
  }
  bool find(const Image &image, Pixel &p, int radius, double threshold) const {
    if (energy < 1600 || !image.k.inside(p, 8 + radius))
      return false;
    int x = int(p.x + 0.5), y = int(p.y + 0.5), bx = x, by = y;
    double best = 0, second = 0;
    int step = radius > 4 ? 2 : 1;
    for (int j = y - radius; j <= y + radius; j += step) {
      for (int i = x - radius; i <= x + radius; i += step) {
        double score = at(image, i, j);
        bool far = std::abs(i - bx) > 3 || std::abs(j - by) > 3;
        if (score > best) {
          if (far)
            second = best;
          best = score;
          bx = i;
          by = j;
        } else if (far)
          second = std::max(score, second);
      }
    }
    if (step > 1) {
      int u = bx, v = by;
      for (int j = v - 1; j <= v + 1; j++)
        for (int i = u - 1; i <= u + 1; i++) {
          double score = at(image, i, j);
          if (score > best) {
            best = score;
            bx = i;
            by = j;
          }
        }
    }
    if (best < threshold || best - second < 0.035)
      return false;
    p = {bx + peak(at(image, bx - 1, by), best, at(image, bx + 1, by)),
         by + peak(at(image, bx, by - 1), best, at(image, bx, by + 1))};
    return true;
  }
};

inline Matches follow(const Image &source, const Pose &origin, const Matches &points,
                      const Image &live, const Pose &guess, int radius, double threshold) {
  Matches matches;
  for (auto &m : points) {
    V r = guess.local(m.point);
    if (r.z < 0.2)
      continue;
    Pixel p = live.k.project(r);
    double scale = source.k.fx * r.z / (live.k.fx * origin.local(m.point).z);
    if (!(scale > 0.4 && scale < 2.5))
      continue;
    Patch patch(source, m.pixel, scale);
    if (patch.find(live, p, radius, threshold))
      matches.push_back({m.point, p});
  }
  return matches;
}
} // namespace vision
