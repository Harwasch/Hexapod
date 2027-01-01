#pragma once
#include "Reach.hpp"
#include "Search.hpp"

namespace vision {
// During a tilt, keep one recent, directly surveyed level view. It
// supplies appearance only. Its pixels never acquire invented depths.
struct Refind {
  std::optional<Observation> level, pending;
  std::optional<Registration> spare, audit;
  double checkedAt = -1e10;
  Pose checked;
  bool missed = false;
  double trusted = -1e10, yaw = 0;
  int agreements = 0;
  bool confirming = false;
  std::vector<uint8_t> first;

  Reach reach;
  bool returning = false, assisted = false;

  void expire() {
    level.reset();
    returning = false;
    pending.reset();
    spare.reset();
    audit.reset();
    checkedAt = -1e10;
  }
  void advance(const DTPrior &packet, double now) {
    if (audit && now - audit->time > .6)
      audit.reset();
    if (level && (now - level->time > 2.5 || !reach.advance(packet, now)))
      expire();
  }
  // Remove only rotation about the camera right axis. The ordinary
  // pitch gate still compares the measured tilt to the gimbal sensor.
  static Pose horizontal(Pose pose) {
    double y = (pose.q * V{0, 0, 1}).y;
    pose.q = pose.q * tilt(std::asin(std::clamp(y, -1., 1.)));
    return pose;
  }
  Pose seed(const DTPrior &packet) const {
    auto p = horizontal(level->pose);
    p.q = p.q * tilt(packet.gimbal + packet.pitch);
    return p;
  }
  bool levelled(const DTPrior &packet) const {
    return level && std::abs(packet.gimbal + packet.pitch) < .06;
  }
  void remember(const Observation &last, const DTPrior &packet, bool fixed, double sigma) {
    trusted = last.time;
    spare.reset();
    audit.reset();
    checkedAt = -1e10;
    missed = false;
    confirming = returning = false;
    pending.reset();
    if (!fixed || !Reach::valid(packet, last.time))
      return;
    if (last.points.size() >= 64 && std::abs((last.pose.q * V{0, 0, 1}).y) <= .04) {
      level = last;
      yaw = packet.yaw;
    }
    // A proved tilted resection updates the last position, never the
    // appearance. Check that undoing pitch still gives the same bearing.
    if (level) {
      if (norm((level->pose.q.inverse() * horizontal(last.pose).q).v) > .09 ||
          norm(level->pose.p - last.pose.p) > .10) {
        expire();
        return;
      }
      reach.reset(last.pose, last.time, packet, sigma);
    }
  }

  // A cold match has no continuity evidence. On a short return to
  // the very same view, test the new appearance in BOTH orientations.
  // Keep the original two-to-one margin against every reflected key.
  // Direct competitors still compete against the original phone score.
  int controlSupport(const Registration &scan, const DTPrior &packet, double now) {
    if (!level || scan.winner < 0 || scan.support < 32 || scan.fits[scan.winner].cells < 6 ||
        scan.time < level->time || now - level->time > 2.5 ||
        !(std::abs(std::remainder(packet.yaw - yaw, 2 * std::acos(-1.))) < .08 &&
          std::abs(packet.gimbal + packet.pitch) < .06 && norm(packet.velocity) < .18))
      return 0;
    for (auto &[pose, count] : scan.alternatives)
      if (2 * count >= scan.support && !reach.excludes(pose, packet.offset)) {
        expire();
        return 0;
      }
    auto &a = level->image;
    auto &b = scan.query;
    if (a.k.w != b.k.w || a.k.h != b.k.h ||
        norm((level->pose.q.inverse() * scan.fits[scan.winner].pose.q).v) > .045)
      return 0;
    // These correspondences are the original phone observations.
    // Re-check their last measured appearance in both orientations,
    // within the same small motion window. Neither fit is published.
    auto check = [&](const Image &live) {
      auto pairs = follow(a, level->pose, level->points, live, seed(scan.prior), 10, .82);
      return consensus(live.k, pairs, seed(scan.prior), false);
    };
    auto direct = check(b);
    if (direct.count() < 64 || direct.cells < 8 || direct.rms > 1.48 ||
        norm(direct.pose.p - level->pose.p) > .07 ||
        norm((direct.pose.q.inverse() * seed(scan.prior).q).v) > .025 ||
        norm(direct.pose.p - scan.fits[scan.winner].pose.p) > .07)
      return 0;
    Image mirror = b;
    mirror.k = scan.flipped;
    for (int i = 0; i < mirror.k.h; i++) {
      auto start = mirror.pixels.begin() + i * mirror.k.w;
      std::reverse(start, start + mirror.k.w);
    }
    return direct.count() > 2 * check(mirror).count() ? direct.count() : 0;
  }

  void certify(Pose pose, double now) {
    checked = pose;
    checkedAt = now;
    audit.reset();
  }

  // A motion prior may survive darkness. It can still find patches
  // quickly, but cannot break a tie after a sustained visual loss.
  bool unique(const std::vector<Reference> &spin, const Image &image, const DTPrior &packet,
              Pose pose, double now) {
    if (now - checkedAt <= .6 && norm(checked.p - pose.p) < .15 &&
        norm((horizontal(checked).q.inverse() * horizontal(pose).q).v) < .08)
      return true;
    if (!audit)
      audit.emplace(image, packet, now);
    if (!audit->advance(spin, 32))
      return false;
    auto fresh = audit->finish(spin, audit->query, audit->prior, audit->time);
    audit.reset();
    if (!fresh.count() || norm(fresh.pose.p - pose.p) >= .15 ||
        norm((horizontal(fresh.pose).q.inverse() * horizontal(pose).q).v) >= .08)
      return false;
    certify(fresh.pose, now);
    return true;
  }

  bool needed(double now) const { return trusted > -1e10 && now - trusted > .45; }
  bool recent(double now) const {
    return pending && now - pending->time >= .001 && now - pending->time <= .24;
  }
  bool verify(const Image &frame, const Fit &fit, double now) {
    if (fit.count() < 32 || fit.cells < 6 || fit.rms > 1.48) {
      pending.reset();
      return false;
    }
    auto body = horizontal(fit.pose);
    if (!recent(now) || norm(body.p - pending->pose.p) > .045 ||
        norm((body.q.inverse() * pending->pose.q).v) > .025)
      agreements = 0;
    if (!agreements)
      first = frame.pixels;
    else if (frame.pixels == first) {
      pending.reset();
      return false;
    }
    pending = Observation{frame, body, {}, now};
    return ++agreements >= 3;
  }
};
} // namespace vision
