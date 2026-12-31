#pragma once
#include "Chain.hpp"
#include <optional>

namespace vision {
// Large patches retain low-frequency structure when the codec removes
// grass blades. Test the predicted epipolar line against perpendicular
// and displaced controls. No terrain height, absolute pose or artificial
// point can come from this test. The instantaneous scale comes from the
// velocity chord, with its full common error.
struct Flow {
  std::optional<Observation> previous;

  static Image smooth(const Image &src) {
    Image dst = src;
    int w = src.k.w;
    for (int j = 1; j < src.k.h - 1; ++j)
      for (int i = 1; i < w - 1; ++i) {
        auto p = src.pixels.data() + j * w + i;
        dst.pixels[j * w + i] = uint8_t((4 * p[0] + 2 * (p[-1] + p[1] + p[w] + p[-w]) + p[w - 1] +
                                         p[w + 1] + p[-w - 1] + p[-w + 1] + 8) /
                                        16);
      }
    return dst;
  }

  Fit check(const Image &src, Pose pose, double time) {
    auto ref = std::move(previous);
    previous = Observation{smooth(src), pose, {}, time};
    if (!ref || time - ref->time > .35 || time <= ref->time)
      return {};
    auto &image = previous->image;
    auto &k = image.k;
    auto &old = ref->image;
    if (k.w != old.k.w || k.h != old.k.h || k.w < 160 || k.h < 90)
      return {};
    Fit full = match(*ref, image, pose);
    if (full.support() || k.w < 320 || k.h < 180 || k.w % 2 || k.h % 2)
      return full;
    // A sub-pixel change in viewpoint can replace individual blades
    // of grass, yet preserve the shape of a patch of turf. Integrate
    // over a larger footprint and retry the same correspondence gates.
    // Never sum support across scales or use these rays for stereo.
    Observation base{half(old), ref->pose, {}, ref->time};
    auto wide = match(base, half(image), pose);
    wide.rms *= 2;
    return wide;
  }
  static Image half(const Image &src) {
    Image dst = src;
    int w = src.k.w;
    auto &k = dst.k;
    k.w /= 2;
    k.h /= 2;
    k.fx /= 2;
    k.fy /= 2;
    k.cx = (k.cx - .5) * .5;
    k.cy = (k.cy - .5) * .5;
    dst.pixels.resize(k.w * k.h);
    for (int j = 0; j < k.h; ++j)
      for (int i = 0; i < k.w; ++i) {
        auto p = src.pixels.data() + 2 * (j * w + i);
        dst.pixels[j * k.w + i] = (p[0] + p[1] + p[w] + p[w + 1] + 2) / 4;
      }
    return dst;
  }
  static Fit match(const Observation &ref, const Image &image, Pose pose) {
    auto &k = image.k;
    auto &old = ref.image;
    int tested = 0, count = 0;
    unsigned cells = 0;
    double residual = 0, weight = 0, yawSum = 0;
    auto grid = sites(image, 24, 14);
    for (auto p : grid) {
      Patch patch(image, p);
      if (patch.energy < 1600)
        continue;
      V ray = k.ray(p);
      Epipolar ep(ref, pose, ray);
      auto d = ep.direction, t = ep.offset;
      if (d.z < .4)
        continue;
      Pixel origin = old.k.project(d);
      if (!old.k.inside(origin, 12))
        continue;
      ++tested;
      double pixels = norm(cross(d, t)) * old.k.fx / (d.z * d.z);
      double step = 1 / std::max(1., pixels);
      double score = 0, other = 0;
      Pixel peak{};
      for (int l = 0; l <= 40 && l * step <= 1.5; ++l) {
        auto r = d + t * (l * step);
        if (r.z < .3)
          break;
        auto q = old.k.project(r);
        if (!old.k.inside(q, 11))
          break;
        auto c = patch.at(old, int(q.x + .5), int(q.y + .5));
        if (c > score) {
          if (q.squared(peak) > 16)
            other = score;
          peak = q;
          score = c;
        } else if (q.squared(peak) > 16)
          other = std::max(c, other);
      }
      if (score < .72 || score - other < .055 || !patch.find(old, peak, 2, .80))
        continue;
      // Reject broad, non-unique peaks on straight edges and stripes.
      int x = int(peak.x + .5), y = int(peak.y + .5);
      if (!old.k.inside(peak, 12))
        continue;
      double center = patch.at(old, x, y);
      if (center - std::max({patch.at(old, x - 5, y), patch.at(old, x + 5, y),
                             patch.at(old, x, y - 5), patch.at(old, x, y + 5)}) <
          .07)
        continue;
      V q = old.k.ray(peak), a = cross(d, q), b = cross(t, q);
      double rho = std::clamp(-dot(a, b) / (dot(b, b) + 1e-12), 0., 1.5);
      V h = d + t * rho;
      if (h.z < .3)
        continue;
      double e = old.k.project(h).squared(peak);
      if (e > 2.25)
        continue;
      int cell = int(4 * p.x / k.w) + 4 * int(3 * p.y / k.h);
      cells |= 1u << cell;
      ++count;
      residual += e;
      V normal = cross(q, t);
      double slope = dot(normal, cross({0, 1, 0}, d));
      yawSum += slope * dot(normal, d);
      weight += slope * slope;
    }
    int regions = __builtin_popcount(cells);
    double yaw = -yawSum / (weight + 1e-6);
    if (count < 32 || regions < 6 || count * 5 < tested || residual > count || std::abs(yaw) > .012)
      return {};
    Fit result;
    result.pose = pose;
    result.pose.q = Rotation{{0, yaw * .5, 0}, 1} * pose.q;
    result.bearings = count;
    result.cells = regions;
    result.rms = std::sqrt(residual / count);
    return result;
  }
};
} // namespace vision
