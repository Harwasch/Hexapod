#pragma once
#include "Motion.hpp"
#include <optional>

namespace vision {
// Register a single immutable query in slices. A partial search can
// never produce a pose: the best match may have a twin in the last slice.
struct Registration {
  Image query;
  Features live, mirror;
  Camera flipped;
  DTPrior prior;
  double time;
  size_t cursor = 0;
  size_t paired = 0;
  std::vector<Fit> fits;
  std::vector<std::pair<Pose, int>> alternatives;
  size_t best = 0;
  int winner = -1, reflected = 0, support = 0;
  explicit Registration(const Image &frame, DTPrior packet, double now)
      : query(frame), live(frame.corners()), flipped(frame.k), prior(packet), time(now) {
    flipped.cx = frame.k.w - 1 - flipped.cx;
  }
  bool advance(const std::vector<Reference> &spin, int budget) {
    if (live.size() < 20)
      return true;
    while (cursor < 2 * spin.size() && budget-- > 0) {
      // Interleave the two orientations. A strong reflected match
      // can veto a query before a quick turn has left its neighbourhood.
      // Only rejection is allowed early. Acceptance still checks every
      // reference and every possible reflected competitor.
      // After the first slice, finish the direct pass first. When
      // it has no candidates, there is no need for more mirror work.
      if (cursor == spin.size() + paired && winner < 0)
        return true;
      bool early = cursor < 2 * paired;
      bool reverse = early ? cursor % 2 == 1 : cursor >= spin.size() + paired;
      size_t index = early ? cursor / 2 : cursor - (reverse ? spin.size() : paired);
      cursor++;
      if (reverse && mirror.empty()) {
        mirror = query.corners(true);
        for (auto &f : mirror)
          f.pixel.x = flipped.w - 1 - f.pixel.x;
      }
      auto &ref = spin[index];
      auto m = associate(ref, reverse ? mirror : live);
      if (reverse && int(m.size()) * 2 < support)
        continue;
      auto fit = consensus(reverse ? flipped : query.k, m, ref.pose, true);
      if (reverse) {
        if (fit.cells >= 4) {
          reflected = std::max(reflected, fit.count());
          alternatives.emplace_back(fit.pose, fit.count());
        }
        continue;
      }
      if (fit.count() < 10 || fit.cells < 4 || fit.count() * 3 < int(m.size()))
        continue;
      if (fit.count() > support) {
        best = index;
        support = fit.count();
        winner = int(fits.size());
      }
      fits.push_back(std::move(fit));
    }
    return cursor >= 2 * spin.size();
  }
  bool blocked() const { return support >= 40 && 2 * reflected >= support; }
  Fit finish(const std::vector<Reference> &spin, const Image &frame, DTPrior packet, double now,
             int controlSupport = 0) const {
    if (winner < 0 || support < 14 || fits[winner].cells < 5 ||
        reflected * 2 >= std::max(support, controlSupport))
      return {};
    auto &fit = fits[winner];
    for (auto &other : fits) {
      if (2 * other.count() >= support && (norm(fit.pose.p - other.pose.p) > 0.15 ||
                                           norm((fit.pose.q.inverse() * other.pose.q).v) > 0.08))
        return {};
    }
    if (now == time)
      return fit;
    // Only a fresh fit to the current picture may be published.
    Pose seed = fit.pose;
    double dt = now - time;
    if (dt > 0.6 || !std::isfinite(packet.yaw) || !std::isfinite(prior.yaw)) {
      auto &ref = spin[best];
      auto features = frame.corners();
      auto m = associate(ref, features);
      auto latest = consensus(frame.k, m, ref.pose, true);
      if (latest.count() >= 14 && latest.cells >= 5 && latest.count() * 2 >= int(m.size()) &&
          norm(latest.pose.p - fit.pose.p) < std::min(0.5, dt * 2 + .05) &&
          norm((latest.pose.q.inverse() * fit.pose.q).v) < 0.21)
        return latest;
      if (dt > 0.6)
        return {};
      // A new camera without heading telemetry may have turned several
      // degrees during the scan. Estimate rotation from corresponding
      // live descriptors. It only seeds the fresh metric PnP below.
      auto rays = live;
      for (auto &f : rays)
        f.point = query.k.ray(f.pixel);
      auto pairs = associate({fit.pose, std::move(rays), 0, query}, features);
      if (pairs.size() >= 12) {
        std::vector<double> horizontal, vertical;
        for (auto &pair : pairs) {
          V a = pair.point, b = frame.k.ray(pair.pixel);
          horizontal.push_back(std::atan(a.x) - std::atan(b.x));
          vertical.push_back(std::atan(b.y) - std::atan(a.y));
        }
        auto median = [](auto &v) {
          auto mid = v.begin() + v.size() / 2;
          std::nth_element(v.begin(), mid, v.end());
          return *mid;
        };
        double yaw = median(horizontal), pitch = median(vertical);
        if (std::hypot(yaw, pitch) < std::min(.42, dt * 2 + .05))
          seed.q = seed.q * Rotation{{pitch * .5, yaw * .5, 0}, 1};
      }
    }
    if (std::isfinite(packet.yaw) && std::isfinite(prior.yaw) && std::isfinite(prior.gimbal) &&
        std::isfinite(packet.gimbal)) {
      double yaw = std::remainder(packet.yaw - prior.yaw, 2 * std::acos(-1.));
      if (std::abs(yaw) < 2 * dt + .08) {
        auto body = seed.q * tilt(-prior.gimbal);
        auto q = Rotation{{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)} * body;
        if (norm(prior.velocity) < 2 && norm(packet.velocity) < 2)
          seed.p = seed.p + (body * flip(prior.velocity) + q * flip(packet.velocity)) * (dt / 2);
        auto arm = flip(packet.offset);
        seed.q = q * tilt(packet.gimbal);
        seed.p = seed.p + seed.q * arm - fit.pose.q * arm;
      }
    }
    auto m = follow(query, fit.pose, fit.inliers, frame, seed, 12, .8);
    auto current = consensus(frame.k, m, seed, false);
    if (current.count() >= 14 && current.cells >= 5 && current.count() * 2 >= int(m.size()))
      return current;
    // The original inliers may already be at the edge of a fast turn.
    // Reproject a bounded sample from the same unambiguous reference.
    auto &ref = spin[best];
    Matches source;
    size_t stride = (ref.points.size() + 179) / 180;
    for (size_t i = 0; i < ref.points.size(); i += stride)
      source.push_back({ref.points[i].point, ref.points[i].pixel});
    Matches rays;
    if (!std::isfinite(prior.yaw)) {
      // The original query may have only a handful of descriptor matches.
      // Densify those with geometry before transferring them to this image.
      auto dense = follow(ref.image, ref.pose, source, query, fit.pose, 4, .82);
      rays = follow(query, fit.pose, dense, frame, seed, 12, .82);
    } else
      rays = follow(ref.image, ref.pose, source, frame, seed, 12, .82);
    auto check = consensus(frame.k, rays, seed, false);
    if (check.count() >= 24 && check.cells >= 6 && check.count() * 2 >= int(rays.size()) &&
        norm(check.pose.p - seed.p) < .10 && norm((check.pose.q.inverse() * seed.q).v) < .05)
      return check;
    // During the first accelerating yaw, an arrival-time compass
    // can miss the new exposure by more than the flow search radius.
    // If the original query passed the full ambiguity and mirror scan,
    // solve again with fresh descriptors and check the measured turn.
    if (dt <= .6 && std::isfinite(packet.yaw) && std::isfinite(prior.yaw)) {
      auto fresh = associate(ref, frame.corners());
      auto pose = consensus(frame.k, fresh, ref.pose, true);
      if (pose.count() >= 24 && pose.cells >= 6 && pose.count() * 2 >= int(fresh.size()) &&
          norm(pose.pose.p - seed.p) < .10 && norm((pose.pose.q.inverse() * seed.q).v) < .05)
        return pose;
    }
    return {};
  }
};
} // namespace vision
