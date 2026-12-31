#pragma once
#include "Geometry.hpp"

namespace vision {
struct Descriptor {
  uint64_t a = 0, b = 0;
  __attribute__((always_inline)) int distance(Descriptor d) const {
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
  explicit Image(DTLens lens, const uint8_t *src) : k(lens) {
    // Bound retained keyframe memory independently of decoder output size.
    int w = k.w, h = k.h;
    double factor = std::max(w, h) / 480.;
    if (factor <= 1) {
      pixels.assign(src, src + w * h);
      return;
    }
    lens.width = std::max(1, int(std::round(w / factor)));
    lens.height = std::max(1, int(std::round(h / factor)));
    k = Camera(lens);
    pixels.resize(k.w * k.h);
    for (int y = 0; y < k.h; y++)
      for (int x = 0; x < k.w; x++) {
        int x0 = x * w / k.w, x1 = (x + 1) * w / k.w, y0 = y * h / k.h, y1 = (y + 1) * h / k.h;
        int sum = 0;
        for (int j = y0; j < y1; j++)
          for (int i = x0; i < x1; i++)
            sum += src[j * w + i];
        pixels[y * k.w + x] = sum / ((x1 - x0) * (y1 - y0));
      }
  }
  // All sampling callers check the complete footprint before converting to integer.
  double sample(double x, double y) const {
    int i = int(x), j = int(y);
    double u = x - i, v = y - j;
    auto p = pixels.data() + j * k.w + i;
    return (p[0] * (1 - u) + p[1] * u) * (1 - v) + (p[k.w] * (1 - u) + p[k.w + 1] * u) * v;
  }
  // Grid maxima can select different phases of identical tiles and make
  // even a nearest-neighbour ratio appear unique. Check image periodicity
  // independently of the detector, including one-axis repeats.
  bool periodic() const {
    auto repeated = [&](int length, int increment) {
      for (int period = 6; period <= length / 2; period++) {
        double total = 0, residual = 0;
        int dx = increment == 1 ? period : 0, dy = increment == 1 ? 0 : period;
        for (int y = 2; y < k.h - dy - 2; y += 11)
          for (int x = 2; x < k.w - dx - 2; x += 13) {
            auto a = pixels.data() + y * k.w + x;
            auto b = a + period * increment;
            for (int step : {2, 2 * k.w}) {
              int u = a[step] - a[-step], v = b[step] - b[-step];
              total += u * u + v * v;
              residual += (u - v) * (u - v);
            }
          }
        if (total > 10000 && residual < 0.09 * total)
          return true;
      }
      return false;
    };
    return repeated(k.w, 1) || repeated(k.h, k.w);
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
    int grid = std::max(9, std::max(k.w, k.h) / 36);
    for (int top = 11; top < k.h - 11; top += grid) {
      for (int left = 11; left < w - 11; left += grid) {
        double highest = 1800;
        int at = -1;
        for (int y = top; y < std::min(k.h - 11, top + grid); y++) {
          for (int x = left; x < std::min(w - 11, left + grid); x++) {
            auto p = blur.data() + y * w + x;
            int xx = 0, xy = 0, yy = 0;
            for (int j = -2 * w; j <= 2 * w; j += w) {
              for (int i = j - 2; i <= j + 2; i++) {
                int dx = p[i + 2] - p[i - 2], dy = p[i + 2 * w] - p[i - 2 * w];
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

// Zero-mean, unit-length luma thumbnails. With a fixed image budget,
// comparison cost is independent of flight duration or camera resolution.
struct Thumbnail {
  static constexpr int width = 24, height = 14;
  static constexpr int n = (width - 4) * (height - 4);
  bool valid = false;
  float data[width * height] = {};
  Thumbnail() = default;
  explicit Thumbnail(const Image &image) {
    if (image.k.w < width || image.k.h < height)
      return;
    for (int y = 0; y < height; ++y)
      for (int x = 0; x < width; ++x) {
        int sum = 0;
        for (int j = 0; j < 6; ++j) {
          int v = (12 * y + 2 * j + 1) * image.k.h / (12 * height);
          for (int i = 0; i < 6; ++i) {
            int u = (12 * x + 2 * i + 1) * image.k.w / (12 * width);
            sum += image.pixels[image.k.w * v + u];
          }
        }
        data[y * width + x] = sum / 36.f;
      }
    valid = true;
  }
  struct Warp {
    int dx, dy;
    double scale;
    std::array<float, n> values;
  };
  static bool normalize(std::array<float, n> &x) {
    float sum = 0, norm = 0;
    for (float q : x)
      sum += q;
    for (float &q : x) {
      q -= sum / n;
      norm += q * q;
    }
    if (norm < 4 * n)
      return false;
    float factor = 1 / std::sqrt(norm);
    for (float &q : x)
      q *= factor;
    return true;
  }
  std::vector<Warp> variants() const {
    std::vector<Warp> warps;
    if (!valid)
      return warps;
    for (double scale : {1., .88, 1.12})
      for (int j = -1; j <= 1; ++j)
        for (int i = -1; i <= 1; ++i) {
          Warp a{i, j, scale, {}};
          int k = 0;
          for (int y = 2; y < height - 2; ++y)
            for (int x = 2; x < width - 2; ++x) {
              double u = std::clamp((x - 11.5) * scale + 11.5 + i, 0., width - 1.001);
              double v = (y - 6.5) * scale + 6.5 + j;
              auto p = data + int(v) * width + int(u);
              double f = u - int(u), g = v - int(v);
              a.values[k++] = (1 - g) * ((1 - f) * p[0] + f * p[1]) +
                              g * ((1 - f) * p[width] + f * p[width + 1]);
            }
          if (normalize(a.values))
            warps.push_back(a);
        }
    return warps;
  }
  std::pair<double, double> compare(const std::vector<Warp> &warps, int &dx, int &dy,
                                    double &scale) const {
    std::array<float, n> direct, mirror;
    int k = 0;
    for (int y = 2; y < height - 2; ++y)
      for (int x = 2; x < width - 2; ++x) {
        mirror[k] = data[y * width + width - 1 - x];
        direct[k++] = data[y * width + x];
      }
    if (!normalize(direct) || !normalize(mirror))
      return {};
    float best = 0, rival = 0;
    for (auto &w : warps) {
      float normal = 0, flipped = 0;
      for (int i = 0; i < n; ++i) {
        normal += w.values[i] * direct[i];
        flipped += w.values[i] * mirror[i];
      }
      if (normal > best) {
        best = normal;
        dx = w.dx;
        dy = w.dy;
        scale = w.scale;
      }
      rival = std::max(flipped, rival);
    }
    return {best, rival};
  }
};

struct Reference {
  Pose pose;
  Features points;
  double uncertainty;
  Image image;
  double bound = 0;
  Thumbnail small{image};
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
    int stable = 0;
    for (int j = -1; j <= 1; j++)
      for (int i = -1; i <= 1; i++)
        if (std::abs(depth[(y + j) * dk.w + x + i] - d) < 0.05 * d)
          ++stable;
        else if (depth[(y + j) * dk.w + x + i] > 0)
          stable -= 9;
    if (stable < 6)
      continue;
    f.point = pose.world(ray * d);
    result.push_back(f);
  }
  return result;
}

inline __attribute__((always_inline)) void nearest(const Feature &f, const Feature *live, int count,
                                                   int &first, int &second, int &index) {
  for (int i = 0; i < count; i++) {
    int d = f.code.distance(live[i].code);
    if (d < first) {
      second = first;
      first = d;
      index = i;
    } else if (d < second)
      second = d;
  }
}

#if defined(__linux__) && defined(__x86_64__)
__attribute__((target("popcnt"))) inline void nearestHardware(const Feature &f, const Feature *live,
                                                              int count, int &first, int &second,
                                                              int &index) {
  nearest(f, live, count, first, second, index);
}
#endif

inline Matches associate(const Reference &ref, const Features &live) {
  Matches m;
  std::vector<int> distance(live.size(), 129), owner(live.size(), -1);
  for (auto &f : ref.points) {
    int first = 129, second = 129, index = -1;
#if defined(__linux__) && defined(__x86_64__)
    if (__builtin_cpu_supports("popcnt"))
      nearestHardware(f, live.data(), int(live.size()), first, second, index);
    else
#endif
      nearest(f, live.data(), int(live.size()), first, second, index);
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
