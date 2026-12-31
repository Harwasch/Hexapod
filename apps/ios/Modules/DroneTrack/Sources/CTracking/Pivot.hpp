#pragma once
#include "Field.hpp"

namespace vision {
// On a pivot a timing error moves the whole picture together. Search
// two angles once, instead of expanding every feature's search radius.
// This only proposes a seed. It gives no inliers to the metric solver.
inline std::optional<Pose> pivotSeed(const std::vector<Reference> &spin, const Image &live,
                                     const Guide &guide) {
  auto &p = guide.raw;
  if (!guide.valid || guide.travel > .12 || guide.age > .6 ||
      !(norm(p.velocity) < .18 && std::isfinite(p.pitch) && std::isfinite(p.gimbal)))
    return {};
  Pose base = guide.centre;
  V arm = flip(p.offset), body = base.p - base.q * arm;
  auto orient = [&](double yaw, double pitch) {
    auto q = Rotation{{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)} * base.q * tilt(pitch);
    Pose pose = base;
    pose.p = body + q * arm;
    pose.q = q;
    return pose;
  };
  V look = base.q * V{0, 0, 1};
  double dx = std::remainder(p.yaw - guide.previous.yaw, 2 * std::acos(-1.));
  double dy = p.pitch + p.gimbal - std::asin(std::clamp(-look.y, -1., 1.));
  if (!(std::abs(dx) < .25 && std::abs(dy) < .32))
    return {};
  Pose predicted = orient(dx, dy);
  std::vector<std::pair<double, size_t>> order;
  for (size_t i = 0; i < spin.size(); ++i) {
    auto &r = spin[i];
    double score = norm((r.pose.q.inverse() * predicted.q).v) + .04 * norm(r.pose.p - predicted.p);
    if (score < .48)
      order.emplace_back(score, i);
  }
  std::sort(order.begin(), order.end());
  struct Sample {
    V point;
    Patch patch;
  };
  std::vector<Sample> points;
  // At the edge of the pitch sweep the nearest reference can contain
  // only ceiling or only floor. Sample the overlap of several bearings.
  for (size_t k = 0; k < std::min<size_t>(4, order.size()); k++) {
    auto &r = spin[order[k].second];
    size_t cap = points.size() + 26;
    size_t n = std::min<size_t>(r.points.size(), 220);
    for (size_t i = 0; i < n && points.size() < cap; i++) {
      auto &f = r.points[i * r.points.size() / n];
      V local = predicted.local(f.point);
      if (local.z < .2 || !live.k.inside(live.k.project(local), 10))
        continue;
      double scale = r.image.k.fx * local.z / (live.k.fx * r.pose.local(f.point).z);
      if (!(scale > .4 && scale < 2.5))
        continue;
      Patch patch(r.image, f.pixel, scale);
      if (f.point.y - predicted.p.y > 1 && f.point.y - r.pose.p.y > .6 &&
          f.point.y - predicted.p.y > .35 * norm(local)) {
        auto plane = planePatch(r, f.point, predicted, live.k, live.k.project(local));
        if (plane.energy >= 1600)
          patch = plane;
      }
      if (patch.energy >= 1600)
        points.push_back({f.point, patch});
    }
  }
  if (points.size() < 20)
    return {};
  std::optional<Pose> seed;
  double best = 0;
  for (int j = -14; j <= 14; j++) {
    for (int i = -6; i <= 6; i++) {
      Pose candidate = orient(dx + .012 * i, dy + .012 * j);
      double score = 0;
      for (auto &s : points) {
        V v = candidate.local(s.point);
        if (v.z < .2)
          continue;
        Pixel u = live.k.project(v);
        if (live.k.inside(u, 8))
          score += std::max(0., s.patch.at(live, int(u.x + .5), int(u.y + .5)) - .4);
      }
      if (score > best) {
        best = score;
        seed = candidate;
      }
    }
  }
  return seed;
}
} // namespace vision
