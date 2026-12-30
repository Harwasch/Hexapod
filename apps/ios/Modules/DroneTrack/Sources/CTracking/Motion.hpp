#pragma once
#include "Stereo.hpp"

namespace vision {

// Integrate *differences* in heading. A drone's compass zero is arbitrary.
// This predicts patch centres only. Body translation is in the body frame,
// while the optical centre also swings with both yaw and gimbal pitch.
struct Prediction {
  Pose camera;
  bool valid = false;
};

inline Rotation tilt(double pitch) { return {{std::sin(pitch / 2), 0, 0}, std::cos(pitch / 2)}; }

inline Prediction predict(Pose camera, DTPrior previous, DTPrior current, double dt) {
  if (!(dt > 0 && dt < 0.25 && norm(previous.velocity) < 2.3 && norm(current.velocity) < 2.3 &&
        std::isfinite(previous.gimbal) && std::isfinite(current.gimbal)))
    return {};
  double yaw = std::remainder(current.yaw - previous.yaw, 2 * std::acos(-1.0));
  if (!(std::abs(yaw) < 0.06 + 2 * dt &&
        std::abs(current.gimbal - previous.gimbal) < 0.06 + 2 * dt))
    return {};
  Rotation oldBody = camera.q * tilt(-previous.gimbal);
  Rotation body = Rotation{{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)} * oldBody;
  if ((body * V{0, 1, 0}).y < 0.86)
    return {};
  V start = oldBody * flip(previous.velocity);
  V end = body * flip(current.velocity);
  if (norm(end - start) > 0.3 + 3 * dt)
    return {};
  Rotation q = body * tilt(current.gimbal);
  V arm = flip(current.offset);
  V delta = (start + end) * (0.5 * dt);
  camera.p = camera.p + delta + (q * arm - camera.q * arm);
  camera.q = q;
  return {camera, true};
}

// Keep a bounded search prior through visual dropouts. It can veto an
// implausible alias but is never a pose measurement in its own right.
struct Guide {
  double time = -1e10, travel = 0, age = 0;
  DTPrior raw{}, previous{};
  Pose centre;
  bool valid = false;
  V zero{};
  double heightBias = 0, samples = 0, scale = 1, weight = 0;
  V start{}, integral{};
  double distance = 0;
  bool calibrating = false;

  Prediction advance(DTPrior &packet, double now) {
    double dt = now - time;
    time = now;
    DTPrior p = packet;
    // Pictures normally lag the telemetry stream. Interpolate between
    // recent samples, with a bounded nominal 80 ms timing offset.
    if (dt > 0 && dt < 0.25 && std::isfinite(raw.yaw) && std::isfinite(packet.yaw) &&
        std::isfinite(raw.gimbal) && std::isfinite(packet.gimbal) &&
        norm(raw.velocity - packet.velocity) < 0.6 && std::abs(raw.gimbal - packet.gimbal) < 0.45) {
      double w = std::min(1., 0.08 / dt);
      p.velocity = p.velocity * (1 - w) + raw.velocity * w;
      p.yaw += w * std::remainder(raw.yaw - p.yaw, 2 * std::acos(-1.));
      p.gimbal += w * (raw.gimbal - p.gimbal);
      if (std::abs(raw.altitude - p.altitude) < 0.3)
        p.altitude += w * (raw.altitude - p.altitude);
    }
    raw = packet;
    packet = p;
    packet.velocity = (p.velocity - zero) * scale;
    packet.altitude -= heightBias;
    auto step = predict(centre, previous, packet, dt);
    previous = packet;
    if (!valid || !step.valid) {
      valid = false;
      calibrating = false;
      return {};
    }
    V arm = flip(packet.offset);
    V movement = step.camera.p - centre.p - (step.camera.q * arm - centre.q * arm);
    integral = integral + movement * (1 / scale);
    distance += norm(movement);
    travel += norm(movement);
    age += dt;
    centre = step.camera;
    double residual = -packet.altitude - (centre.p.y - (centre.q * arm).y);
    if (std::abs(residual) < 0.12)
      centre.p.y += 0.14 * residual;
    step.camera = centre;
    return step;
  }

  // Learn zero-rate offsets only at visually anchored hovers. Estimate
  // speed gain from long chords between independent spin registrations.
  void observe(Pose camera) {
    auto &p = previous;
    V arm = flip(p.offset);
    V body = camera.p - camera.q * arm;
    if (norm(p.velocity) < 0.04 && (!valid || norm(centre.p - camera.p) < 0.025)) {
      double alpha = 1 / std::min(40., ++samples);
      V candidate = zero + p.velocity * (alpha / scale);
      if (norm(candidate) < 0.05)
        zero = candidate;
      double dh = p.altitude + body.y;
      if (std::abs(dh) < 0.1 && std::abs(heightBias + dh * alpha) < 0.1)
        heightBias += dh * alpha;
    }
    if (!calibrating || distance > 4 || norm(integral) > 1.25) {
      if (calibrating && norm(integral) > 1.25) {
        double gain = dot(integral, body - start) / dot(integral, integral);
        if (std::abs(gain - 1) < 0.085 && norm(body - start - integral * gain) < 0.08) {
          scale += (gain - scale) / std::min(15., ++weight);
        }
      }
      start = body;
      integral = {};
      distance = 0;
      calibrating = true;
    }
    if (valid) {
      // Average the yaw innovation. Exposure jitter during fast turns
      // must not rotate subsequent legs of the path.
      Rotation dq = camera.q * centre.q.inverse();
      if (dq.w < 0)
        dq = {dq.v * (-1), -dq.w};
      camera.q = Rotation{dq.v * 0.18, dq.w} * centre.q;
      camera.p = centre.p * 0.25 + camera.p * 0.75;
    }
    centre = camera;
    travel = age = 0;
    valid = true;
  }
  double uncertainty() const { return 0.004 * age + travel * (weight < 3 ? 0.04 : 0.022); }
};

// In a new room, long-lived LiDAR tracks may all leave the image. The
// translation scale then comes from the last calibrated speed prior. Fit
// relative rotation to epipolar residuals on fresh image pairs. These
// short rays must never become trusted metric points or grant a lock.
inline Fit relativeMotion(const Observation &old, const Image &frame, Pose predicted) {
  const auto &k = frame.k;
  V t = predicted.local(old.pose.p);
  Rotation r = predicted.q.inverse() * old.pose.q;
  if (norm(t) < 0.008 || norm(t) > 0.18)
    return {};
  bool occupied[12] = {};
  Fit fit;
  double yawSum = 0, yawWeight = 0;
  int tested = 0;
  for (int j = 0; j < 12; j++)
    for (int i = 0; i < 20; i++) {
      Pixel p = {(i + .5) * old.image.k.w / 20, (j + .5) * old.image.k.h / 12};
      V d = r * old.image.k.ray(p);
      if (d.z < 0.5)
        continue;
      Pixel origin = k.project(d);
      if (!k.inside(origin, 12))
        continue;
      Patch patch(old.image, p);
      if (patch.energy < 3400)
        continue;
      tested++;
      double parallax = norm(cross(d, t)) * k.fx / (d.z * d.z);
      if (parallax < 3)
        continue;
      double step = std::max(0.05, 1.4 / parallax);
      Pixel peak{};
      double best = 0, second = 0;
      for (double rho = 0.1; rho < 3; rho += step) {
        V h = d + t * rho;
        if (h.z < 0.4)
          continue;
        Pixel candidate = k.project(h);
        if (!k.inside(candidate, 12))
          continue;
        double score = patch.at(frame, int(candidate.x + .5), int(candidate.y + .5));
        bool far = candidate.squared(peak) > 16;
        if (score > best) {
          if (far)
            second = best;
          best = score;
          peak = candidate;
        } else if (far)
          second = std::max(second, score);
      }
      if (best < 0.76 || best - second < 0.06 || !patch.find(frame, peak, 3, 0.85))
        continue;
      V u = k.ray(peak), a = cross(d, u), b = cross(t, u);
      if (dot(b, b) < 1e-6)
        continue;
      double rho = -dot(a, b) / dot(b, b);
      if (!(rho > 0.09 && rho < 3.1 && (d + t * rho).z > 0.25))
        continue;
      double e = k.project(d + t * rho).squared(peak);
      if (e > 4)
        continue;
      V normal = cross(u, t);
      double slope = dot(normal, cross({0, 1, 0}, d));
      yawSum += slope * dot(normal, d);
      yawWeight += slope * slope;
      fit.rms += e;
      fit.inliers.push_back({old.pose.world(old.image.k.ray(p) * (1 / rho)), peak});
      int cell = j / 4 * 4 + i / 5;
      if (!occupied[cell]) {
        occupied[cell] = true;
        fit.cells++;
      }
    }
  if (fit.count() < 18 || fit.cells < 5 || fit.count() * 6 < tested)
    return {};
  double yaw = yawSum / (yawWeight + 1e-6);
  if (!(std::abs(yaw) < 0.025))
    return {};
  fit.pose = predicted;
  fit.pose.q = predicted.q * Rotation{{0, yaw / 2, 0}, 1};
  fit.rms = std::sqrt(fit.rms / fit.count());
  return fit;
}
} // namespace vision
