#pragma once
#include "Motion.hpp"

namespace vision {
// Structure update with fixed keyframe poses. A node is never fitted
// against points it created. The pose half of the update (resect) runs
// first on the next exposure. Archived phone depths remain immutable.
template <typename Keys> int bundle(Observation &live, const Keys &keys) {
  struct Shot {
    const Observation *view;
    double floor;
  };
  // One candidate per baseline bin, selected by actual covisibility.
  // The same wall seen repeatedly at rest supplies only one vote.
  Shot window[6] = {};
  int count[6] = {};
  int limit = 20;
  for (auto it = keys.rbegin(); it != keys.rend() && limit-- > 0; ++it) {
    const auto &v = it->view;
    double b = norm(v.pose.p - live.pose.p);
    if (v.time >= live.time || b < .10 || b > 2.4 ||
        norm((v.pose.q.inverse() * live.pose.q).v) > .25)
      continue;
    int bin = std::min(5, int(b / .32));
    int visible = 0;
    for (size_t i = 0; i < live.points.size(); i += 5) {
      V p = v.pose.local(live.points[i].point);
      if (p.z > .2 && v.image.k.inside(v.image.k.project(p), 14))
        ++visible;
    }
    if (visible > count[bin]) {
      window[bin] = {&v, std::sqrt(it->variance)};
      count[bin] = visible;
    }
  }
  int revised = 0;
  if (!window[1].view && !window[2].view)
    return 0;
  for (auto &m : live.points) {
    if (m.scaleSigma <= 0 || m.birth < 0)
      continue;
    V ray = live.image.k.ray(m.pixel);
    double z = live.pose.local(m.point).z;
    if (z < .2)
      continue;
    double rho = 1 / z, sum = 0, weight = 0;
    double maxChord = 0, maxDisparity = 0, floor = m.poseSigma;
    struct Measurement {
      V d, t;
      Pixel p;
      const Camera *k;
    };
    Measurement observations[6];
    int n = 0;
    for (auto &shot : window) {
      if (!shot.view)
        continue;
      auto &key = *shot.view;
      auto &k = key.image.k;
      Epipolar e(key, live.pose, ray);
      V q = e.direction + e.offset * rho;
      double scale = live.image.k.fx * q.z / k.fx;
      if (e.direction.z < .45 || scale < .55 || scale > 1.85)
        continue;
      Pixel p = k.project(q);
      if (!k.inside(p, 13))
        continue;
      Patch patch(live.image, m.pixel, scale);
      if (!patch.find(key.image, p, 4, .86))
        continue;
      V r = k.ray(p);
      V a = cross(e.direction, r), b = cross(e.offset, r);
      double h = dot(b, b);
      if (h < .001)
        continue;
      double inv = -dot(a, b) / h;
      V check = e.direction + e.offset * inv;
      if (std::abs(inv - rho) > .15 * rho || check.z < .4 || k.project(check).squared(p) > 1.5)
        continue;
      double w = 1 / (q.z * q.z);
      sum -= dot(a, b) * w;
      weight += h * w;
      rho = sum / weight;
      observations[n++] = {e.direction, e.offset, p, &k};
      floor = std::max(floor, shot.floor);
      maxChord = std::max(maxChord, norm(e.offset));
      maxDisparity = std::max(maxDisparity, std::sqrt(k.project(e.direction).squared(p)));
    }
    if (n < 3 || maxChord < .45 || maxDisparity < 12 || std::abs(z * rho - 1) > .15)
      continue;
    double worst = 0;
    for (int i = 0; i < n; ++i) {
      auto &o = observations[i];
      V q = o.d + o.t * rho;
      worst = std::max(worst, q.z > .4 ? o.k->project(q).squared(o.p) : 100.);
    }
    // Common endpoint uncertainty is never divided by the number
    // of sites. Demand an actual improvement over the original range.
    double sigma =
        std::hypot(std::max(1., std::sqrt(worst)) / maxDisparity, std::sqrt(.0002) / maxChord);
    if (worst <= 2.25 && sigma < m.scaleSigma) {
      m.point = live.pose.world(ray * (1 / rho));
      m.poseSigma = floor;
      m.chord = maxChord;
      m.scaleSigma = sigma;
      ++revised;
    }
  }
  return revised;
}
} // namespace vision
