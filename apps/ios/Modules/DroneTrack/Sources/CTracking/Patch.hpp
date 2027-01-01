#pragma once
#include "Features.hpp"
#if defined(__SSE2__)
#include <emmintrin.h>
#endif

namespace vision {
// Zero-mean normalized correlation on a 13 px footprint. Integer candidate
// sampling keeps epipolar search cheap. Reject low contrast on either side.
struct Patch {
  alignas(16) int16_t values[7][8] = {};
  int sum = 0;
  double energy = 0;
  Patch() = default;
  Patch(const Image &image, Pixel p, double scale = 1) {
    if (!image.k.inside(p, int(std::ceil(scale * 6))))
      return;
    int ss = 0;
    for (int j = -3; j <= 3; j++)
      for (int i = -3; i <= 3; i++) {
        int v = int(image.sample(p.x + i * 2 * scale, p.y + j * 2 * scale) + 0.5);
        values[j + 3][i + 3] = int16_t(v);
        sum += v;
        ss += v * v;
      }
    energy = ss - sum * sum / 49.;
  }
  double at(const Image &image, int x, int y) const {
    int s = 0, ss = 0, xy = 0;
    int w = image.k.w;
    auto p = image.pixels.data() + w * (y - 6) + x - 6;
#if defined(__SSE2__)
    // Seven alternate bytes per row. Both loads stay within the same
    // 13-pixel footprint, even in the bottom right of the last row.
    __m128i sums = _mm_setzero_si128(), squares = sums, products = sums;
    for (int j = 0; j < 7; j++) {
      const auto *row = p + 2 * w * j;
      auto lo = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(row));
      auto hi = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(row + 5));
      auto v = _mm_and_si128(_mm_unpacklo_epi64(lo, _mm_srli_si128(hi, 3)), _mm_set1_epi16(255));
      auto u = _mm_load_si128(reinterpret_cast<const __m128i *>(values[j]));
      sums = _mm_add_epi16(sums, v);
      squares = _mm_add_epi32(squares, _mm_madd_epi16(v, v));
      products = _mm_add_epi32(products, _mm_madd_epi16(u, v));
    }
    auto reduce = [](__m128i x) {
      x = _mm_add_epi32(x, _mm_srli_si128(x, 8));
      return _mm_cvtsi128_si32(_mm_add_epi32(x, _mm_srli_si128(x, 4)));
    };
    s = reduce(_mm_madd_epi16(sums, _mm_set1_epi16(1)));
    ss = reduce(squares);
    xy = reduce(products);
#else
    for (int j = 0; j < 7; j++) {
      for (int i = 0; i < 7; i++) {
        int v = p[j * 2 * w + i * 2];
        s += v;
        ss += v * v;
        xy += v * values[j][i];
      }
    }
#endif
    double var = ss - s * s / 49.;
    return var < 1200 ? 0 : (xy - s * sum / 49.) / std::sqrt(energy * var);
  }
  static double peak(double a, double b, double c) {
    if (b <= a || b <= c)
      return 0;
    return (a - c) * 0.5 / (a + c - 2 * b);
  }
  bool find(const Image &image, Pixel &p, int radius, double threshold,
            double *quality = nullptr) const {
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
    if (quality)
      *quality = best;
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
      matches.push_back({m.point, p, m.poseSigma});
  }
  return matches;
}
} // namespace vision
