#pragma once
#include "Motion.hpp"

namespace vision {
// A stationary start has an independent pose measurement. Use it to
// predict *where to look*. The live correspondences still have to solve
// the six unknowns of the optical pose, including pitch and height.
struct Pad {
  struct View {
    size_t index;
    Matches visible;
  };
  Pose launch;
  std::vector<View> views;
  double bound = 0;
  bool ready = false;

  int prepare(const std::vector<Reference> &spin, Pose body, V arm, Camera lens) {
    launch = body;
    Pose seed = body;
    seed.p = seed.world(arm);
    bool uncertain = false;
    std::vector<View> candidates;
    for (size_t i = 0; i < spin.size(); ++i) {
      auto &ref = spin[i];
      V d = ref.pose.p - seed.p;
      if (std::hypot(d.x, d.z) > 2 || -d.y < .15 || -d.y > 1.7 ||
          norm((ref.pose.q.inverse() * seed.q).v) > .45)
        continue;
      if (!(ref.bound >= 0 && ref.bound <= .05 && ref.uncertainty <= .03)) {
        uncertain = true;
        continue;
      }
      if (ref.image.periodic())
        continue;
      View view{i, {}};
      unsigned cells = 0;
      for (auto &m : ref.points) {
        V q = seed.local(m.point);
        if (q.z < .5 || norm(q) > 5 || norm(m.point - ref.pose.p) > 5)
          continue;
        auto p = lens.project(q);
        if (!lens.inside(p, 16) || Patch(ref.image, m.pixel).energy < 1600)
          continue;
        cells |= 1u << (int(4 * p.x / lens.w) + 4 * int(3 * p.y / lens.h));
        view.visible.push_back({m.point, m.pixel});
      }
      if (view.visible.size() >= 24 && __builtin_popcount(cells) >= 5)
        candidates.push_back(std::move(view));
    }
    if (candidates.size() < 3)
      return uncertain ? 1 : 2;
    std::stable_sort(candidates.begin(), candidates.end(),
                     [](auto &a, auto &b) { return a.visible.size() > b.visible.size(); });
    if (candidates.size() > 24)
      candidates.resize(24);
    // Check parallax and metric scale using the phone pictures alone.
    // Duplicated frames and a stack of rotations at one point cannot pass.
    bool baseline = false;
    for (auto &a : candidates) {
      auto &ref = spin[a.index];
      if (std::any_of(views.begin(), views.end(),
                      [&](auto &b) { return norm(ref.pose.p - spin[b.index].pose.p) < .12; }))
        continue;
      for (auto &b : candidates) {
        auto &other = spin[b.index];
        if (norm(ref.pose.p - other.pose.p) < .18 || other.image.pixels == ref.image.pixels)
          continue;
        baseline = true;
        auto shared = follow(ref.image, ref.pose, a.visible, other.image, other.pose, 3, .8);
        int agree = 0;
        for (auto &m : shared)
          if (other.image.k.project(other.pose.local(m.point)).squared(m.pixel) <= 4)
            ++agree;
        if (agree >= 16) {
          views.push_back(std::move(a));
          bound = std::max(bound, ref.bound);
          break;
        }
      }
      if (views.size() >= 6)
        break;
    }
    if (!baseline)
      return 3;
    if (views.size() < 3)
      return 4;
    for (auto &a : views)
      for (auto &b : views) {
        auto d = body.q.inverse() * (spin[a.index].pose.p - spin[b.index].pose.p);
        if (std::hypot(d.x, d.y) >= .35)
          ready = true;
      }
    return ready ? 0 : 3;
  }

  Fit solve(const std::vector<Reference> &spin, const Image &image, DTPrior prior,
            double &sigma) const {
    if (!ready || !std::isfinite(prior.gimbal) || std::abs(prior.gimbal) > .25)
      return {};
    Pose seed = launch;
    seed.q = seed.q * tilt(prior.gimbal);
    seed.p = seed.world(flip(prior.offset));
    Matches all;
    std::vector<size_t> ends;
    for (auto &v : views) {
      auto &ref = spin[v.index];
      Matches source;
      const size_t n = std::min<size_t>(v.visible.size(), 120);
      for (size_t i = 0; i < n; ++i)
        source.push_back(v.visible[i * v.visible.size() / n]);
      auto matches = follow(ref.image, ref.pose, source, image, seed, 6, .8);
      all.insert(all.end(), matches.begin(), matches.end());
      ends.push_back(all.size());
      sigma = std::max(sigma, ref.uncertainty);
    }
    auto fit = consensus(image.k, all, seed, false);
    if (fit.count() < 24 || fit.cells < 5 || fit.count() * 2 < int(all.size()) || fit.rms > 1.48 ||
        norm((fit.pose.q.inverse() * seed.q).v) > .05)
      return {};
    // Require support from different phone centres, and count a live
    // feature observed by several views only once for spatial support.
    size_t start = 0;
    int supporting = 0;
    std::array<bool, 60 * 34> occupied{};
    int unique = 0;
    for (auto end : ends) {
      int inliers = 0;
      for (size_t i = start; i < end; ++i) {
        auto &m = all[i];
        auto q = fit.pose.local(m.point);
        if (q.z <= .15 || image.k.project(q).squared(m.pixel) >= 9)
          continue;
        ++inliers;
        auto &used =
            occupied[int(m.pixel.y * 34 / image.k.h) * 60 + int(m.pixel.x * 60 / image.k.w)];
        if (!used) {
          used = true;
          ++unique;
        }
      }
      supporting += inliers >= 8;
      start = end;
    }
    if (supporting < 2 || unique < 24)
      return {};
    return fit;
  }
};
} // namespace vision
