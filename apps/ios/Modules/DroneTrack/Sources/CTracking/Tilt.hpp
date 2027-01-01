#pragma once
#include "Field.hpp"

namespace vision {
// Pure rotation gives a direction, never a range. Solve the small
// remaining rotation after the encoder prediction. A consistent flow
// field can centre the next PnP search but cannot publish a pose.
struct Bearings {
  int count = 0;
  Pose seed{};
};

inline Bearings bearingTurn(const Observation &previous, const Image &live, Pose predicted, V arm) {
  Bearings result{0, predicted};
  auto delta = predicted.q.inverse() * previous.pose.q;
  if (norm(delta.v) > .22 || norm(predicted.p - previous.pose.p) > .16)
    return result;
  struct Pair {
    double pitch, yaw;
    int cell;
  };
  std::vector<Pair> matches;
  std::vector<double> x, y;
  for (auto p : sites(previous.image, 16, 10)) {
    auto d = delta * previous.image.k.ray(p);
    if (d.z < .5)
      continue;
    auto u = live.k.project(d);
    if (!live.k.inside(u, 20))
      continue;
    Patch patch(previous.image, p, previous.image.k.fx * d.z / live.k.fx);
    if (!patch.find(live, u, 10, .84))
      continue;
    V m = live.k.ray(u);
    double pitch = std::atan(m.y) - std::atan2(d.y, d.z);
    double yaw = std::atan2(d.x, d.z) - std::atan(m.x);
    int cell = int(u.x * 4 / live.k.w) + 4 * int(u.y * 3 / live.k.h);
    matches.push_back({pitch, yaw, cell});
    x.push_back(pitch);
    y.push_back(yaw);
  }
  if (x.size() < 24)
    return result;
  auto median = [](auto &v) {
    auto mid = v.begin() + v.size() / 2;
    std::nth_element(v.begin(), mid, v.end());
    return *mid;
  };
  double pitch = median(x), yaw = median(y);
  unsigned regions = 0;
  int stable = 0;
  for (auto m : matches) {
    if (std::hypot(pitch - m.pitch, yaw - m.yaw) * live.k.fx > 2.5)
      continue;
    regions |= 1u << m.cell;
    ++stable;
  }
  if (stable < 24 || 3 * stable < 2 * int(matches.size()) || __builtin_popcount(regions) < 6 ||
      std::hypot(pitch, yaw) > .05)
    return result;
  result.count = stable;
  result.seed.q = predicted.q * Rotation{{pitch * .5, yaw * .5, 0}, 1};
  result.seed.p = predicted.p + (result.seed.q * arm - predicted.q * arm);
  return result;
}

// A near-pure turn makes inverse range unstable. Require the SAME
// rays to agree with two earlier, independently accepted exposures.
// Search one shared inverse depth including infinity, then verify the
// pixel in both directions. These observations never enter landmarks.
inline void angularSupport(Local &local, const Chain &chain, const Image &live) {
  auto &fit = local.fit;
  if (local.metric < 24 || fit.bearings || fit.rms > 1.25 || fit.cells < 4 ||
      chain.recent.size() < 2)
    return;
  // A failed exposure can occupy the newest slot but has no
  // trusted landmarks. Skip it rather than losing both baselines.
  auto it = chain.recent.rbegin(), end = chain.recent.rend();
  while (it != end && it->points.empty())
    ++it;
  if (it == end)
    return;
  const auto &a = *it++;
  while (it != end && it->points.empty())
    ++it;
  if (it == end)
    return;
  const auto &b = *it;
  if (chain.recent.back().time - b.time > .36 || norm(a.pose.p - fit.pose.p) > .16 ||
      norm(b.pose.p - fit.pose.p) > .28 || norm((b.pose.q.inverse() * fit.pose.q).v) > .2)
    return;
  int eligible = 0, verified = 0;
  unsigned mask = 0;
  double cost = 0;
  for (Pixel u : sites(live, 16, 10)) {
    Patch templatePatch(live, u);
    V ray = live.k.ray(u);
    Epipolar one(a, fit.pose, ray), two(b, fit.pose, ray);
    if (templatePatch.energy < 2100 || one.direction.z < .55 || two.direction.z < .55 ||
        !a.image.k.inside(a.image.k.project(one.direction), 14) ||
        !b.image.k.inside(b.image.k.project(two.direction), 14))
      continue;
    ++eligible;
    Pixel p{}, q{};
    double best = .68;
    // Step at most one pixel on the longest chord. A patch
    // without a distinctive maximum cannot pass the reverse test.
    double step = 1 / std::max(1., live.k.fx * std::max(norm(one.offset), norm(two.offset)));
    for (int i = 0; i < 48 && i * step < 1.5; ++i) {
      V x = one.direction + one.offset * (i * step), y = two.direction + two.offset * (i * step);
      if (x.z < .5 || y.z < .5)
        break;
      auto v = a.image.k.project(x), w = b.image.k.project(y);
      if (!a.image.k.inside(v, 12) || !b.image.k.inside(w, 12))
        continue;
      double similarity = std::min(templatePatch.at(a.image, int(v.x + .5), int(v.y + .5)),
                                   templatePatch.at(b.image, int(w.x + .5), int(w.y + .5)));
      if (similarity > best) {
        best = similarity;
        p = v;
        q = w;
      }
    }
    if (!p.x)
      continue;
    double worst = 0;
    auto agrees = [&](const Image &im, Pixel predicted) {
      auto actual = predicted, back = u;
      if (!templatePatch.find(im, actual, 3, .84) || predicted.squared(actual) > 2.25 ||
          !Patch(im, actual).find(live, back, 3, .84) || u.squared(back) > 1)
        return false;
      worst = std::max({worst, predicted.squared(actual), u.squared(back)});
      return true;
    };
    if (!agrees(a.image, p) || !agrees(b.image, q))
      continue;
    ++verified;
    cost += worst;
    mask |= 1u << (int(u.x * 4 / live.k.w) + 4 * int(u.y * 3 / live.k.h));
  }
  int cells = __builtin_popcount(mask);
  if (verified >= 24 && verified * 4 >= eligible && cells >= 6) {
    fit.rms = std::sqrt((fit.rms * fit.rms * fit.count() + cost) / (fit.count() + verified));
    fit.bearings = verified;
    fit.cells = std::max(fit.cells, cells);
  }
}

// Recover phone ranges as the ground enters the lower edge of a
// picture, even when this thin strip alone cannot solve a pose.
// Never back-project a bearing onto an assumed ground plane. Only the
// original measured point may survive to vote on a future exposure.
inline int carryGround(const std::vector<Reference> &spin, Observation &view, double floor) {
  const auto &k = view.image.k;
  auto &pose = view.pose;
  std::vector<std::pair<double, size_t>> order;
  for (size_t i = 0; i < spin.size(); ++i) {
    auto &r = spin[i];
    double angle = norm((r.pose.q.inverse() * pose.q).v);
    double distance = norm(r.pose.p - pose.p);
    if (angle > .65 || distance > 5 || !(r.bound <= .05 && r.uncertainty <= .03))
      continue;
    order.emplace_back(angle + .1 * distance, i);
  }
  std::sort(order.begin(), order.end());
  bool occupied[48 * 27] = {};
  auto cell = [&](Pixel u) { return int(48 * u.x / k.w) + 48 * int(27 * u.y / k.h); };
  for (auto &m : view.points)
    if (k.inside(m.pixel, 1))
      occupied[cell(m.pixel)] = true;
  int tested = 0, kept = 0;
  for (size_t i = 0; i < std::min<size_t>(8, order.size()); ++i) {
    auto &r = spin[order[i].second];
    size_t n = std::min<size_t>(240, r.points.size());
    for (size_t j = 0; j < n; ++j) {
      auto &m = r.points[j * r.points.size() / n];
      V q = pose.local(m.point);
      if (q.z < .25 || m.point.y - pose.p.y < .4 || m.point.y - r.pose.p.y < .4)
        continue;
      auto u = k.project(q);
      if (!k.inside(u, 13) || occupied[cell(u)])
        continue;
      if (++tested > 400 || kept >= 72 || view.points.size() >= 260)
        return kept;
      // The horizontal approximation is a photometric warp only.
      // It is not used to assign a depth or to claim free space.
      auto patch = planePatch(r, m.point, pose, k, u);
      auto p = u;
      if (!patch.find(view.image, p, 3, .84) || p.squared(u) > 2.25 || occupied[cell(p)])
        continue;
      occupied[cell(p)] = true;
      view.points.push_back({m.point, p, std::max(floor, r.bound / 3), r.uncertainty});
      kept++;
    }
  }
  return kept;
}
} // namespace vision
