#pragma once
#include "Motion.hpp"

namespace vision {
// A chord in the spin frame. This is an independent search prior, never
// a pose. Only an accepted registration at the surveyed stationary pad
// can initialize the compass zero. Never learn wind as a sensor bias.
struct Integral {
  bool active = false;
  V position{}, speed{}, datum{}, bias{};
  double stamp = 0, yaw = 0, pitch = 0, zero = 0, heightZero = 0;
  double elapsed = 0, distance = 0, missedVariance = 0;
  Pose exposure;
  static Rotation level(double yaw) { return {{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)}; }

  void start(const Pose &launch, const Pose &camera, const DTPrior &packet) {
    if (!packet.grounded ||
        !(norm(packet.velocity) < .05 && std::isfinite(packet.yaw) &&
          std::isfinite(packet.altitude) && std::isfinite(packet.gimbal) &&
          std::isfinite(packet.sampleTime) && std::abs(packet.altitude + launch.p.y) < .1))
      return;
    if (norm((launch.q.inverse() * camera.q * tilt(-packet.gimbal)).v) > .04)
      return;
    *this = {};
    active = true;
    exposure = camera;
    datum = position = launch.p;
    heightZero = packet.altitude + launch.p.y;
    stamp = packet.sampleTime;
    auto f = launch.q * V{0, 0, 1};
    yaw = packet.yaw;
    pitch = packet.gimbal;
    zero = std::atan2(f.x, f.z) - yaw;
    bias = packet.velocity;
  }

  // Motion packets and pictures have different cadence and latency.
  // Integrate on the packet clock, then interpolate the two endpoints
  // to image time. A receipt gap charges an acceleration uncertainty.
  Prediction advance(const DTPrior &p, double drift) {
    if (!active)
      return {};
    if (p.grounded) {
      // A stationary aircraft may deliver the same image repeatedly.
      // Advance no distance, never issue a fix from these packets.
      if (elapsed == 0 && std::isfinite(p.sampleTime) && p.sampleTime > stamp &&
          norm(p.velocity - bias) < .05 && std::abs(p.altitude + datum.y - heightZero) < .10 &&
          std::abs(std::remainder(p.yaw - yaw, 2 * std::acos(-1.))) < .05)
        stamp = p.sampleTime;
      return {};
    }
    double dt = p.sampleTime - stamp;
    if (!std::isfinite(p.sampleTime))
      return {};
    if (!(dt > .001 && dt <= .5)) {
      active = false;
      return {};
    }
    double delta = std::remainder(p.yaw - yaw, 2 * std::acos(-1.));
    double tiltStep = p.gimbal - pitch;
    if (!(std::abs(delta) < .06 + dt * 2 && std::abs(tiltStep) < .06 + dt * 2 &&
          std::abs(p.pitch) < .25 && std::abs(p.altitude) < 100 && norm(p.velocity) < 3.5))
      return {};
    zero -= drift * dt;
    auto next = level(zero + p.yaw) * flip(p.velocity - bias);
    V step = (speed + next) * (dt * .5);
    V target = position + step;
    double pressure = heightZero - p.altitude;
    if (!(norm(speed - next) < .12 + 4 * dt && std::abs(pressure - target.y) < .15)) {
      active = false;
      return {};
    }
    if (dt > .15)
      missedVariance += std::pow(dt * dt * .5, 2);
    target.y += .25 * (pressure - target.y);
    elapsed += dt;
    distance += norm(step);
    position = target;
    speed = next;
    yaw = p.yaw;
    pitch = p.gimbal;
    stamp = p.sampleTime;
    double fraction = std::clamp(p.lag / dt, -1., 1.);
    exposure.q = level(zero + yaw - delta * fraction) * tilt(pitch - tiltStep * fraction);
    exposure.p = position - speed * (fraction * dt) + exposure.q * flip(p.offset);
    return {exposure, true};
  }

  // Bias acts over time, residual gain and initial heading over the
  // chord, and heading walk over the entire travelled path. Do not
  // divide these terms by image count. Independent motion noise
  // integrates on the packet intervals.
  double sigma() const {
    return std::sqrt(missedVariance + .00009 * elapsed + std::pow(.005 * elapsed, 2) +
                     std::pow(.035 * norm(position - datum), 2) +
                     std::pow(.0005 * distance, 2) * elapsed / 3);
  }
};
} // namespace vision
