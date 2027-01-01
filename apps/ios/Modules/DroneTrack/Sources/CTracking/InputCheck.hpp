#pragma once
#include "Features.hpp"

namespace vision::place {

// A consistent scale error is invisible to single-view PnP. A known camera
// baseline, however, predicts parallax. If the depths are scaled by k, two
// lifts of the same feature disagree by (1-k) times that baseline.
// Require a large, coherent discrepancy. No conclusion from a sparse pair,
// a pure rotation, or an object moving across part of the field.
inline int scaleEvidence(const Reference &a, const Reference &b) {
  V baseline = b.pose.p - a.pose.p;
  double length = norm(baseline);
  if (!(length > .08 && length < 1) || norm((a.pose.q.inverse() * b.pose.q).v) > .2)
    return 0;
  auto matches = associate(a, b.points);
  if (matches.size() < 24)
    return 0;
  int high = 0, low = 0;
  for (auto &m : matches) {
    auto other = std::find_if(b.points.begin(), b.points.end(),
                              [&](auto &p) { return p.pixel.squared(m.pixel) == 0; });
    if (other == b.points.end())
      continue;
    V delta = m.point - other->point;
    double change = dot(delta, baseline) / (length * length);
    if (norm(delta - baseline * change) > length / 3)
      continue;
    high += change > .5;
    low += change < -.4;
  }
  if (3 * high >= 2 * int(matches.size()))
    return 1;
  return 3 * low >= 2 * int(matches.size()) ? -1 : 0;
}

inline bool inconsistentScale(const std::vector<Reference> &spin) {
  int high = 0, low = 0;
  for (size_t i = 1; i < spin.size(); ++i) {
    for (size_t step = 1; step <= std::min<size_t>(2, i); ++step) {
      int vote = scaleEvidence(spin[i - step], spin[i]);
      high += vote > 0;
      low += vote < 0;
      if (high >= 2 || low >= 2)
        return true;
    }
  }
  return false;
}

// Reject an inset picture surrounded on all four sides by a uniform bezel.
// A borderless replay can be indistinguishable from the camera signal.
inline bool inset(const Image &image) {
  int w = image.k.w, h = image.k.h;
  if (w < 32 || h < 32)
    return false;
  int base = image.pixels.front();
  auto edge = [&](int first, int along, int across, int width, int height) {
    for (int row = 0; row < height / 2; ++row) {
      int different = 0;
      for (int i = 0; i < width; ++i)
        different += std::abs(image.pixels[first + row * across + i * along] - base) > 12;
      if (different * 50 > width)
        return row >= height / 32 && different * 3 > width;
    }
    return false;
  };
  return edge(0, 1, w, w, h) && edge(w * (h - 1), 1, -w, w, h) && edge(0, w, 1, h, w) &&
         edge(w - 1, w, -1, h, w);
}
} // namespace vision::place
