#pragma once
#include "Motion.hpp"

namespace vision {

// Exclusion test only. No integral here can supply a pose, restore a
// lock or reduce a variance. The FC decoder rotates horizontal velocity
// by yaw, so its norm does not require a calibrated compass zero.
struct Reach {
  double start = 0, last = 0, receipt = 0, firstAge = 0, heading = 0;
  uint64_t order = 0;
  double speed = 0, gap = 0, distance = 0, turn = 0;
  V centre{}, forward{};
  double bound = 0;

  static constexpr double delay = .375; // 55 ms plus a 320 ms late packet
  static constexpr double camera = .15;
  static bool valid(const DTPrior &p, double t) {
    return p.order && p.received <= t && t - p.received <= .15 && std::isfinite(p.yaw) &&
           norm(p.velocity) < .18 && std::isfinite(p.gimbal + p.pitch);
  }
  static double upper(const DTPrior &p) {
    // FC velocity steps .10 m/s, bias .025, noise .015 per axis.
    return (std::hypot(p.velocity.x, p.velocity.z) + std::sqrt(2.) * (.05 + .025 + .015)) / .91;
  }
  void reset(Pose pose, double t, const DTPrior &p, double sigma) {
    start = last = t;
    receipt = p.received;
    firstAge = t - receipt;
    order = p.order;
    speed = upper(p);
    heading = p.yaw;
    centre = pose.p - pose.q * flip(p.offset);
    forward = pose.q * tilt(-p.gimbal) * V{0, 0, 1};
    bound = 3 * sigma;
    gap = delay;
    distance = turn = 0;
  }
  bool advance(const DTPrior &p, double t) {
    if (!valid(p, t) || !(t > last && t - last <= .4) || p.order < order ||
        (p.order == order ? p.received != receipt : p.received <= receipt))
      return false;
    const double yaw = std::abs(std::remainder(p.yaw - heading, 2 * std::acos(-1.)));
    if (!(yaw < .08))
      return false;
    gap = std::max(gap, p.received - receipt + delay);
    order = p.order;
    receipt = p.received;
    last = t;
    speed = std::max(speed, upper(p));

    // At most 3.2 m/s² between observations. Over a sample interval
    // h <= gap, the two endpoint speed cones add at most a*h²/4
    // to speed*h. Reserve the worst cut into the first triangle
    // (gap²/32) and the one-sided unsampled tail in full. A short
    // leading tail <= camera <= gap/2 is covered by the mean term.
    const double age = t - receipt + delay;
    double mean = gap / 4;
    double extra = gap * gap / 32 + std::max(0., age * age / 2 - age * mean);
    double duration = t - start + camera;
    distance = std::max(distance, (speed + 3.2 * mean) * duration + 3.2 * extra);

    // Each endpoint includes bias 2°, walk 4°, noise .12° and
    // rounding .05°. Include both delays at 2 rad/s, even on a zero.
    double angular = 2 * (2 + 4 + .12 + .05) * std::acos(-1.) / 180;
    turn = std::max(turn, std::min(2 * duration, yaw + angular + 2 * (firstAge + delay + age)));
    return distance < 1 && turn < std::acos(-1.) - .16;
  }

  // Both components must exclude EVERY serious reflected alternative,
  // with the original inter-solution tolerance reserved on each axis.
  bool excludes(Pose rival, DTVec offset) const {
    auto d = rival.p - rival.q * flip(offset) - centre;
    auto a = forward, b = rival.q * V{0, 0, 1};
    auto angle = std::abs(std::atan2(a.x * b.z - a.z * b.x, a.x * b.x + a.z * b.z));
    return std::abs(a.y) < .2 && std::abs(b.y) < .5 &&
           std::hypot(d.x, d.z) > distance + bound + .15 && angle > turn + 2 * std::asin(.08);
  }
};
} // namespace vision
