#pragma once
#include "Geometry.hpp"

namespace vision {
struct Descriptor {
  uint64_t a = 0, b = 0;
  int distance(Descriptor d) const {
    return __builtin_popcountll(a ^ d.a) + __builtin_popcountll(b ^ d.b);
  }
};
struct Feature {
  Pixel pixel;
  Descriptor code;
  V point{};
};
using Features = std::vector<Feature>;

struct Image {
  Camera k;
  std::vector<uint8_t> pixels;
  explicit Image(Camera camera, const uint8_t *src) : k(camera), pixels(src, src + k.w * k.h) {}
  // All sampling callers check the complete footprint before converting to integer.
  double sample(double x, double y) const {
    int i = int(x), j = int(y);
    double u = x - i, v = y - j;
    auto p = pixels.data() + j * k.w + i;
    return (p[0] * (1 - u) + p[1] * u) * (1 - v) + (p[k.w] * (1 - u) + p[k.w + 1] * u) * v;
  }
  Features corners(bool reflected = false) const {
    // A fixed BRIEF pattern on smoothed luma. Spatial quotas keep a moving
    // patch or a single textured object from dominating the pose.
    std::array<int, 256> offsets;
    uint32_t state = 19;
    auto step = [&]() {
      state = state * 1664525u + 1013904223u;
      return int((state >> 16) % 19) - 9;
    };
    for (auto &d : offsets) {
      int a = step(), b = step();
      d = a * (reflected ? -1 : 1) + k.w * b;
    }
    int w = k.w;
    std::vector<uint8_t> blur(w * k.h);
    for (int i = w + 1; i < w * (k.h - 1) - 1; i++) {
      auto p = pixels.data() + i;
      int sum = 0;
      for (int j = -w; j <= w; j += w)
        sum += p[j - 1] + 2 * p[j] + p[j + 1];
      blur[i] = sum / 12;
    }
    Features f;
    int grid = std::max(9, k.w / 25);
    for (int top = 11; top < k.h - 11; top += grid) {
      for (int left = 11; left < w - 11; left += grid) {
        double highest = 1800;
        int at = -1;
        for (int y = top; y < std::min(k.h - 11, top + grid); y++) {
          for (int x = left; x < std::min(w - 11, left + grid); x++) {
            auto p = blur.data() + y * w + x;
            int xx = 0, xy = 0, yy = 0;
            for (int j = -w; j <= w; j += w) {
              for (int i = j - 1; i <= j + 1; i++) {
                int dx = p[i + 1] - p[i - 1], dy = p[i + w] - p[i - w];
                xx += dx * dx;
                yy += dy * dy;
                xy += dx * dy;
              }
            }
            double score = (double(xx) * yy - double(xy) * xy) / (1 + xx + yy);
            if (score > highest) {
              highest = score;
              at = y * w + x;
            }
          }
        }
        if (at < 0)
          continue;
        Descriptor code;
        auto p = blur.data() + at;
        for (int i = 0; i < 128; i += 2) {
          code.a = code.a * 2 + (p[offsets[i]] < p[offsets[i + 1]]);
          code.b = code.b * 2 + (p[offsets[128 + i]] < p[offsets[129 + i]]);
        }
        f.push_back({{double(at % w), double(at / w)}, code});
      }
    }
    return f;
  }
};

struct Reference {
  Pose pose;
  Features points;
  double uncertainty;
};

inline Features lift(const Features &features, Camera k, Camera dk, const float *depth, Pose pose) {
  Features result;
  for (auto f : features) {
    V ray = k.ray(f.pixel);
    Pixel p = dk.project(ray);
    if (!dk.inside(p, 1))
      continue;
    int x = int(p.x + 0.5), y = int(p.y + 0.5);
    float d = depth[y * dk.w + x];
    if (!(d > 0.2 && d < 15))
      continue;
    // Discontinuities often put a foreground descriptor on the far wall.
    bool stable = true;
    for (int j = -1; j <= 1; j++)
      for (int i = -1; i <= 1; i++)
        if (!(std::abs(depth[(y + j) * dk.w + x + i] - d) < 0.05 * d))
          stable = false;
    if (!stable)
      continue;
    f.point = pose.world(ray * d);
    result.push_back(f);
  }
  return result;
}

inline Matches associate(const Reference &ref, const Features &live) {
  Matches m;
  std::vector<int> distance(live.size(), 129), owner(live.size(), -1);
  for (auto &f : ref.points) {
    int first = 129, second = 129, index = -1;
    for (int i = 0; i < int(live.size()); i++) {
      int d = f.code.distance(live[i].code);
      if (d < first) {
        second = first;
        first = d;
        index = i;
      } else if (d < second)
        second = d;
    }
    if (first > 34 || first * 5 >= second * 4 || distance[index] <= first)
      continue;
    if (owner[index] < 0) {
      owner[index] = int(m.size());
      m.emplace_back();
    }
    m[owner[index]] = {f.point, live[index].pixel};
    distance[index] = first;
  }
  return m;
}
} // namespace vision
