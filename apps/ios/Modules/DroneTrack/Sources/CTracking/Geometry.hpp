#pragma once
#include "CTracking.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

namespace vision {
using V = DTVec;
inline V operator+(V a, V b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline V operator-(V a, V b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline V operator*(V a, double s) { return {a.x * s, a.y * s, a.z * s}; }
inline double dot(V a, V b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline double norm(V a) { return std::sqrt(dot(a, a)); }
inline V cross(V a, V b) {
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline V flip(V p) { return {p.x, -p.y, -p.z}; }

struct Rotation {
  V v{};
  double w = 1;
  Rotation inverse() const { return {v * (-1), w}; }
  V operator*(V p) const { return p + cross(v, p * w + cross(v, p)) * 2; }
  Rotation operator*(Rotation b) const {
    V u = v * b.w + b.v * w + cross(v, b.v);
    double a = w * b.w - dot(v, b.v), s = 1 / std::sqrt(dot(u, u) + a * a);
    return {u * s, a * s};
  }
};

struct Pose {
  // Internally +z forward, +y down in camera and world. Right handed throughout.
  V p{};
  Rotation q{};
  Pose() = default;
  explicit Pose(DTPose t) : p(flip(t.p)), q(Rotation{{t.x, -t.y, -t.z}, t.w} * Rotation{}) {}
  DTPose ar() const { return {flip(p), q.v.x, -q.v.y, -q.v.z, q.w}; }
  V world(V v) const { return p + q * v; }
  V local(V v) const { return q.inverse() * (v - p); }
};

struct Pixel {
  double x, y;
  double squared(Pixel b) const {
    double u = x - b.x, v = y - b.y;
    return u * u + v * v;
  }
};

struct Camera {
  int w, h;
  double fx, fy, cx, cy;
  explicit Camera(DTLens k)
      : w(k.width), h(k.height), fx(w * k.fx), fy(h * k.fy), cx(w * k.cx - 0.5),
        cy(h * k.cy - 0.5) {}
  Pixel project(V p) const { return {fx * p.x / p.z + cx, fy * p.y / p.z + cy}; }
  V ray(Pixel p) const { return {(p.x - cx) / fx, (p.y - cy) / fy, 1}; }
  bool inside(Pixel p, int margin) const {
    return p.x >= margin && p.y >= margin && p.x < w - 1 - margin && p.y < h - 1 - margin;
  }
};

struct Match {
  V point;
  Pixel pixel;
  double poseSigma = 0;
  // Relative range uncertainty carried by a triangulated point.
  double scaleSigma = 0;
  double birth = -1;
  double chord = 0;
};
using Matches = std::vector<Match>;

// Pose-only bundle adjustment. Solve for a local camera increment using
// normalized image derivatives. A redescending weight suppresses moving objects.
inline bool refine(Pose &pose, const Camera &k, const Matches &m, int iterations, double cutoff,
                   const Pose *prior = nullptr) {
  for (int iter = 0; iter < iterations; iter++) {
    double a[6][7] = {};
    int used = 0;
    for (auto &match : m) {
      V r = pose.local(match.point);
      if (!(r.z > 0.12))
        continue;
      double z = 1 / r.z, x = r.x * z, y = r.y * z;
      double dx = (match.pixel.x - k.cx) / k.fx - x, dy = (match.pixel.y - k.cy) / k.fy - y;
      double e = (dx * dx * k.fx * k.fx + dy * dy * k.fy * k.fy) / (cutoff * cutoff);
      if (e > 25)
        continue;
      ++used;
      double w = 1 / ((1 + e) * (1 + e));
      double j[7] = {z, 0, -x * z, -x * y, 1 + x * x, -y, dx};
      double l[7] = {0, z, -y * z, -1 - y * y, x * y, x, dy};
      for (int i = 0; i < 6; i++)
        for (int b = i; b <= 6; b++)
          a[i][b] += w * (j[i] * j[b] + l[i] * l[b]);
    }
    if (used < 4)
      return false;
    // Conditional local solve only after ordinary six-axis consensus.
    // A 20 mm step prior competes with up to twelve independent
    // regions, not one independent constraint per correlated pixel.
    if (prior) {
      V offset = pose.local(prior->p);
      double w = used * std::pow(cutoff / (k.fx * .02), 2) / 12.;
      double value[] = {offset.x, offset.y, offset.z};
      for (int i = 0; i < 3; ++i) {
        a[i][i] += w;
        a[i][6] -= w * value[i];
      }
    }
    // Symmetric elimination, rejecting rank deficient samples.
    for (int i = 0; i < 6; i++) {
      if (!(a[i][i] > 1e-10))
        return false;
      for (int j = i + 1; j < 6; j++) {
        double f = a[i][j] / a[i][i];
        for (int b = j; b <= 6; b++)
          a[j][b] -= a[i][b] * f;
      }
    }
    double d[6];
    for (int i = 5; i >= 0; i--) {
      double s = a[i][6];
      for (int j = i + 1; j < 6; j++)
        s -= a[i][j] * d[j];
      d[i] = s / a[i][i];
    }
    V translation = {-d[0], -d[1], -d[2]}, angle = {-d[3], -d[4], -d[5]};
    if (!(norm(translation) < 3 && norm(angle) < 1.5))
      return false;
    pose.p = pose.world(translation);
    pose.q = pose.q * Rotation{angle * 0.5, 1};
    if (dot(translation, translation) + dot(angle, angle) < 1e-12)
      break;
  }
  return true;
}

struct Fit {
  Pose pose;
  Matches inliers;
  int cells = 0;
  double rms = 0;
  int bearings = 0;
  // Set only by direct resection from two verified phone views.
  double surveyed = -1;
  double separation = 0;
  int support() const { return std::max(bearings, count()); }
  int count() const { return int(inliers.size()); }
};

inline Fit consensus(const Camera &k, const Matches &m, Pose seed, bool global,
                     const Pose *prior = nullptr) {
  Pose best = seed;
  double scale = std::max(0.65, k.w / 480.);
  double limit = 3 * scale;
  double highest = 0;
  auto score = [&](Pose pose) {
    double sum = 0;
    for (auto &match : m) {
      V p = pose.local(match.point);
      if (p.z > 0.15)
        sum += std::max(0., 1 - k.project(p).squared(match.pixel) / (limit * limit));
    }
    if (sum > highest) {
      highest = sum;
      best = pose;
    }
  };
  if (m.size() < 10)
    return {};
  score(seed);
  Pose candidate = seed;
  if (refine(candidate, k, m, 7, global ? 40 : 4))
    score(candidate);
  // Deterministic sample consensus from the matched keyframe orientation.
  uint32_t rng = 71;
  Matches subset(4);
  for (int trial = 0; trial < (global ? 160 : 24) && highest < 0.72 * m.size(); trial++) {
    for (auto &sample : subset) {
      rng = rng * 1664525u + 1013904223u;
      sample = m[(rng >> 8) % m.size()];
    }
    candidate = seed;
    if (refine(candidate, k, subset, 7, 200))
      score(candidate);
  }
  if (highest < 6 || !refine(best, k, m, 6, limit, prior))
    return {};
  Fit result;
  result.pose = best;
  bool occupied[12] = {};
  for (auto &match : m) {
    V p = best.local(match.point);
    if (p.z <= 0.15)
      continue;
    double e = k.project(p).squared(match.pixel);
    if (e >= limit * limit)
      continue;
    result.rms += e;
    result.inliers.push_back(match);
    int cell = int(4 * match.pixel.x / k.w) + 4 * int(3 * match.pixel.y / k.h);
    if (!occupied[cell]) {
      occupied[cell] = true;
      result.cells++;
    }
  }
  result.rms = std::sqrt(result.rms / std::max(1, result.count()));
  return result;
}
} // namespace vision
