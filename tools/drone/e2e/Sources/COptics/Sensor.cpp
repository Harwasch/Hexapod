#include "COptics.h"
#include <algorithm>
#include <cmath>
#include <vector>

// A display code of 255 corresponds to one unit of linear intensity.
// Use a square transfer curve for both integration and inverse display.
static inline float linear(float x) { return x * x / (255.f * 255.f); }

static inline float read(float x, float y, const uint8_t *rgb, int w, int h, int c) {
  x = std::clamp(x, 0.f, float(w - 1));
  y = std::clamp(y, 0.f, float(h - 1));
  int i = std::min(int(x), w - 2), j = std::min(int(y), h - 2);
  x -= i;
  y -= j;
  auto p = rgb + 3 * (j * w + i) + c;
  auto q = p + 3 * w;
  return (1 - y) * ((1 - x) * linear(p[0]) + x * linear(p[3])) +
         y * ((1 - x) * linear(q[0]) + x * linear(q[3]));
}

OpticalStats exposeRGB(Optics o, const float *m, const float *depth,
                       const uint8_t *rgb, uint8_t *out, uint8_t *gray) {
  auto random = [&]() {
    o.seed = 1664525u * o.seed + 1013904223u;
    return float(o.seed >> 8) / 16777216.f;
  };
  OpticalStats stats{};
  double mean = 0;
  for (int y = 0; y < o.h; ++y) {
    float row = ((y + .5f) / o.h - .5f) * o.readout;
    float v = (y + .5f - o.cy) / o.fy;
    for (int x = 0; x < o.w; ++x) {
      int i = y * o.w + x;
      float u = (x + .5f - o.cx) / o.fx;
      float z = depth[i];
      // A sky ray rotates but has no translational parallax.
      float inverse = z > 0 ? 1 / z : 0;
      auto ray = [&](int k) {
        return m[k] * u + m[k+1] * v + m[k+2] + m[k+3] * inverse;
      };
      float w = ray(8);
      float dx = 0, dy = 0;
      if (w > 0) {
        dx = (ray(0) / w - u) * o.fx / o.dt;
        dy = (ray(4) / w - v) * o.fy / o.dt;
      }
      float speed = std::sqrt(dx * dx + dy * dy);
      stats.frameMotion = std::max(stats.frameMotion, speed * o.dt);
      stats.smear = std::max(stats.smear, speed * o.exposure);
      stats.skew = std::max(stats.skew, std::abs(row) * speed);
      // Midpoint quadrature. Static scene, linear optical flow over the
      // shutter interval. No invented surfaces at disoccluded borders.
      int taps = speed * o.exposure > .01f ? 5 : 1;
      float electrons = 0;
      if (o.noise) {
        float a = random(), b = random(), c = random();
        electrons = 2 * (a + b + c - 1.5f); // unit variance
      }
      uint8_t *pixel = out + 3 * i;
      for (int c = 0; c < 3; c++) {
        float sum = 0;
        for (int k = 0; k < taps; k++) {
          float t = row + ((k + .5f) / taps - .5f) * o.exposure;
          sum += read(x + t * dx, y + t * dy, rgb, o.w, o.h, c);
        }
        float signal = sum * o.light / taps;
        if (o.noise)
          signal += electrons * std::sqrt(o.white * signal + o.readNoise * o.readNoise) / o.white;
        float value = 255 * std::sqrt(std::clamp(signal * o.gain, 0.f, 1.f));
        pixel[c] = uint8_t(value + .5f);
      }
      gray[i] = uint8_t(.299f * pixel[0] + .587f * pixel[1] + .114f * pixel[2] + .5f);
      mean += gray[i];
    }
  }
  stats.mean = float(mean / (o.w * o.h));
  return stats;
}

// Separable square mean with replicated edges. Sliding sums keep the cost
// independent of the area of the filter, including on flat walls.
static std::vector<float> localMean(int w, int h, int r, const uint8_t *gray) {
  std::vector<int> rows(w * h);
  std::vector<float> mean(w * h);
  for (int y = 0; y < h; ++y) {
    auto pixel = [&](int x) { return gray[y * w + std::clamp(x, 0, w - 1)]; };
    int sum = 0;
    for (int x = -r; x <= r; ++x) sum += pixel(x);
    for (int x = 0; x < w; ++x) {
      rows[y * w + x] = sum;
      sum += pixel(x + r + 1) - pixel(x - r);
    }
  }
  int area = (2 * r + 1) * (2 * r + 1);
  for (int x = 0; x < w; ++x) {
    auto row = [&](int y) { return rows[std::clamp(y, 0, h - 1) * w + x]; };
    int sum = 0;
    for (int y = -r; y <= r; ++y) sum += row(y);
    for (int y = 0; y < h; ++y) {
      mean[y * w + x] = float(sum) / area;
      sum += row(y + r + 1) - row(y - r);
    }
  }
  return mean;
}

void indoorPicture(int w, int h, int radius, float threshold, float detail,
                   float contrast, uint8_t *rgb, uint8_t *gray) {
  const auto base = localMean(w, h, radius, gray);
  const auto near = localMean(w, h, 1, gray);
  for (int i = 0; i < w * h; ++i) {
    // Suppress weak texture after optical integration. Preserve stronger
    // transitions, then expand contrast around the observed midtone.
    float d = near[i] + detail * (gray[i] - near[i]) - base[i];
    float tone = base[i] + std::copysign(std::max(0.f, std::abs(d) - threshold), d);
    int level = int(std::clamp((tone - 112) * contrast + 112.5f, 0.f, 255.f));
    auto p = rgb + 3 * i;
    // Preserve chroma until a channel hits the display gamut.
    float scale = 1;
    for (int c = 0; c < 3; ++c) {
      int delta = p[c] - gray[i];
      if (delta > 0) scale = std::min(scale, float(255 - level) / delta);
      if (delta < 0) scale = std::min(scale, float(-level) / delta);
    }
    for (int c = 0; c < 3; ++c)
      p[c] = uint8_t(std::clamp(level + scale * (p[c] - gray[i]) + .5f, 0.f, 255.f));
    gray[i] = uint8_t(level);
  }
}
