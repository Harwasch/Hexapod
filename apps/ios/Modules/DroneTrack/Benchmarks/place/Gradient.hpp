#pragma once
#include "Features.hpp"

namespace vision::place {
struct Key {
  Pixel pixel;
  V point{};
  int rank = 0;
  std::array<uint8_t, 128> bins{};
  std::array<uint8_t, 4> bucket{};

  void hash() {
    uint32_t r = 51;
    auto next = [&] {
      r = 1664525 * r + 1013904223;
      return r >> 25;
    };
    for (auto &b : bucket) {
      b = 0;
      for (int j = 0; j < 8; ++j) {
        auto a = next(), c = next();
        b = 2 * b + (bins[a] > bins[c]);
      }
    }
  }
  Key reflected(int width) const {
    Key k{};
    k.pixel = {width - 1 - pixel.x, pixel.y};
    // In the dominant-gradient frame a reflection reverses the transverse axis.
    for (int i = 0; i < 128; ++i)
      k.bins[(i ^ 96) / 8 * 8 + ((128 - i) % 8)] = bins[i];
    k.hash();
    return k;
  }
};

using Keys = std::vector<Key>;

// Angles in eighths of a turn. Linear interpolation within each octant.
inline float angle(float x, float y) {
  float a = std::abs(x), b = std::abs(y);
  float t = a > b ? b / a : 2 - a / (b + 1e-6f);
  if (x < 0)
    t = 4 - t;
  return y < 0 ? 8 - t : t;
}

inline Keys extract(const Image &image) {
  Keys keys;
  for (double scale : {1., 1.4, 2.}) {
    int w = int(image.k.w / scale), h = int(image.k.h / scale);
    if (w < 32 || h < 32)
      continue;
    std::vector<uint8_t> small(w * h), smooth(w * h);
    for (int y = 0; y < h - 1; ++y)
      for (int x = 0; x < w - 1; ++x)
        small[y * w + x] = image.sample((x + .5) * scale - .5, (y + .5) * scale - .5);
    for (int i = w + 1; i < w * (h - 1) - 1; ++i) {
      int v = 0;
      for (int j : {i - w, i, i + w})
        v += (small[j - 1] + 2 * small[j] + small[j + 1]) * (j == i ? 2 : 1);
      smooth[i] = v / 16;
    }
    struct Peak {
      float score;
      int index;
    };
    std::vector<Peak> peaks;
    // One structure-tensor maximum per small square, then a quota per scale.
    for (int y = 13; y < h - 14; y += 10)
      for (int x = 13; x < w - 14; x += 10) {
        Peak best{1200, -1};
        for (int j = y; j < std::min(h - 14, y + 10); ++j)
          for (int i = x; i < std::min(w - 14, x + 10); ++i) {
            int a = 0, b = 0, c = 0;
            for (int dy = -w; dy <= w; dy += w)
              for (int dx = -1; dx <= 1; ++dx) {
                auto p = smooth.data() + j * w + i + dy + dx;
                int u = p[1] - p[-1], v = p[w] - p[-w];
                a += u * u;
                b += u * v;
                c += v * v;
              }
            float score = (float(a) * c - float(b) * b) / (a + c + 1);
            if (score > best.score)
              best = {score, j * w + i};
          }
        if (best.index >= 0)
          peaks.push_back(best);
      }
    int n = std::min(128, int(peaks.size()));
    std::partial_sort(peaks.begin(), peaks.begin() + n, peaks.end(),
                      [](Peak a, Peak b) { return a.score > b.score; });
    for (int t = 0; t < n; ++t) {
      auto at = peaks[t].index;
      auto p = smooth.data() + at;
      float hist[16]{};
      for (int y = -5; y <= 5; ++y)
        for (int x = -5; x <= 5; ++x) {
          auto f = p + y * w + x;
          float u = f[1] - f[-1], v = f[w] - f[-w];
          float a = 2 * angle(u, v);
          float weight = std::sqrt(u * u + v * v) / (8 + x * x + y * y);
          hist[int(a) % 16] += weight * (1 - (a - int(a)));
          hist[(int(a) + 1) % 16] += weight * (a - int(a));
        }
      int peak = std::max_element(hist, hist + 16) - hist;
      float theta = peak * .5f, s = std::sin(theta * .78539816f), c = std::cos(theta * .78539816f);
      float bins[128]{}, sum = 1;
      for (int y = -10; y <= 10; ++y)
        for (int x = -10; x <= 10; ++x) {
          float i = (c * x + s * y) * .25f + 1.5f, j = (c * y - s * x) * .25f + 1.5f;
          if (i <= -1 || j <= -1 || i >= 4 || j >= 4)
            continue;
          auto f = p + y * w + x;
          float u = f[1] - f[-1], v = f[w] - f[-w];
          float a = angle(u, v) + 8 - theta, fraction = a - int(a);
          float m = std::sqrt(u * u + v * v) / (36 + x * x + y * y);
          int ix = int(i + 1) - 1, iy = int(j + 1) - 1;
          for (int row = std::max(0, iy); row <= std::min(3, iy + 1); ++row)
            for (int col = std::max(0, ix); col <= std::min(3, ix + 1); ++col) {
              float vote = m * (1 - std::abs(i - col)) * (1 - std::abs(j - row));
              int start = 32 * row + 8 * col;
              bins[start + int(a) % 8] += vote * (1 - fraction);
              bins[start + (int(a) + 1) % 8] += vote * fraction;
              sum += vote;
            }
        }
      Key k{};
      k.rank = t;
      k.pixel = {(at % w + .5) * scale - .5, (at / w + .5) * scale - .5};
      for (int i = 0; i < 128; ++i)
        k.bins[i] = std::min(255.f, 512 * std::sqrt(bins[i] / sum));
      k.hash();
      keys.push_back(k);
    }
  }
  return keys;
}

// Retain strong corners at every scale and in every view. Never shortlist
// locations: even the last key can disprove uniqueness.
inline void budget(Keys &keys, size_t views) {
  size_t cap = 4096 / views;
  if (keys.size() > cap) {
    std::stable_sort(keys.begin(), keys.end(), [](auto &a, auto &b) { return a.rank < b.rank; });
    keys.resize(cap);
  }
  keys.shrink_to_fit();
}

struct Index {
  Keys live;
  std::array<std::vector<int>, 1024> bins;
  Index(const Keys &keys, int mirror) {
    for (auto &k : keys) {
      int id = live.size();
      live.push_back(mirror ? k.reflected(mirror) : k);
      for (int b = 0; b < 4; ++b)
        bins[256 * b + live.back().bucket[b]].push_back(id);
    }
  }

  Matches match(const Keys &reference) const {
    Matches pairs;
    std::vector<int> seen(live.size(), -1), distance(live.size(), 1000000), owner(live.size(), -1);
    for (int r = 0; r < int(reference.size()); ++r) {
      auto &k = reference[r];
      int first = 1000000, second = 1000000, best = -1;
      for (int b = 0; b < 4; ++b)
        for (int i : bins[256 * b + k.bucket[b]]) {
          if (seen[i] == r)
            continue;
          seen[i] = r;
          auto &q = live[i];
          int d = 0;
          for (int j = 0; j < 128; ++j) {
            int e = int(k.bins[j]) - q.bins[j];
            d += e * e;
          }
          if (d < first) {
            best = i;
            second = first;
            first = d;
          } else
            second = std::min(second, d);
        }
      if (first > 65000 || first * 4 >= second * 3 || first >= distance[best])
        continue;
      distance[best] = first;
      if (owner[best] < 0) {
        owner[best] = pairs.size();
        pairs.emplace_back();
      }
      pairs[owner[best]] = {k.point, live[best].pixel};
    }
    return pairs;
  }
};
} // namespace vision::place
