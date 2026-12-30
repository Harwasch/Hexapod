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
  std::vector<Fit> fits;
  size_t best = 0;
  int winner = -1, reflected = 0, support = 0;
  explicit Registration(const Image &frame, DTPrior packet, double now)
      : query(frame), live(frame.corners()), flipped(frame.k), prior(packet), time(now) {
    flipped.cx = frame.k.w - 1 - flipped.cx;
  }
  bool advance(const std::vector<Reference> &spin) {
    if (live.size() < 20)
      return true;
    int budget = 16;
    while (cursor < 2 * spin.size() && budget-- > 0) {
      if (cursor == spin.size()) {
        if (winner < 0)
          return true;
        mirror = query.corners(true);
        for (auto &f : mirror)
          f.pixel.x = flipped.w - 1 - f.pixel.x;
      }
      bool reverse = cursor >= spin.size();
      auto &ref = spin[cursor++ % spin.size()];
      auto m = associate(ref, reverse ? mirror : live);
      if (reverse && int(m.size()) * 2 < support)
        continue;
      auto fit = consensus(reverse ? flipped : query.k, m, ref.pose, true);
      if (reverse) {
        if (fit.cells >= 4)
          reflected = std::max(reflected, fit.count());
        continue;
      }
      if (fit.count() < 10 || fit.cells < 4 || fit.count() * 3 < int(m.size()))
        continue;
      if (fit.count() > support) {
        best = cursor - 1;
        support = fit.count();
        winner = int(fits.size());
      }
      fits.push_back(std::move(fit));
    }
    return cursor >= 2 * spin.size();
  }
  Fit finish(const std::vector<Reference> &spin, const Image &frame, DTPrior packet,
             double now) const {
    if (winner < 0 || support < 14 || fits[winner].cells < 5 || reflected * 2 >= support)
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
      auto m = associate(ref, frame.corners());
      auto latest = consensus(frame.k, m, ref.pose, true);
      if (latest.count() >= 14 && latest.cells >= 5 && latest.count() * 2 >= int(m.size()) &&
          norm(latest.pose.p - fit.pose.p) < std::min(0.5, dt * 2 + .05) &&
          norm((latest.pose.q.inverse() * fit.pose.q).v) < 0.21)
        return latest;
      if (dt > 0.6)
        return {};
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
    if (current.count() < 14 || current.cells < 5 || current.count() * 2 < int(m.size()))
      return {};
    return current;
  }
};
} // namespace vision
