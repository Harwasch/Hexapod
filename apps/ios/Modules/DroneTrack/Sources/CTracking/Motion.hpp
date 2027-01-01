#pragma once
#include "Stereo.hpp"
#include <optional>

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

// Fit scale and two body-fixed velocity offsets from independent metric
// chords. Rotating through a doorway makes a body offset distinguishable
// from a map translation. Bound the normal equations with exponential
// forgetting and keep the factory scale as a prior.
struct SpeedCalibration {
  V origin{}, displacement{}, right{}, forward{}, raw{};
  double duration = 0;
  bool active = false;
  // A clock offset contributes lag * (end speed - start speed)
  // to a displacement. Without this column a ramp from hover looks
  // exactly like gain error or a persistent body-axis bias.
  double normal[4][5] = {};
  V change{};
  double lead = 0;
  int observations = 0;
  double calibratedDistance = 0;

  void add(Rotation before, Rotation after, V v, double dt) {
    if (active) {
      V x = {1, 0, 0}, z = {0, 0, 1};
      right = right + (before * x + after * x) * (dt / 2);
      forward = forward + (before * z + after * z) * (dt / 2);
      change = change + after * v - before * raw;
      displacement = displacement + (before * raw + after * v) * (dt / 2);
      duration += dt;
    }
    raw = v;
  }

  void fix(V point, V &bias, double &scale) {
    auto reset = [&] {
      origin = point;
      active = true;
      change = displacement = right = forward = {};
      duration = 0;
    };
    if (!active) {
      reset();
      return;
    }
    if (duration < 1.6)
      return;
    V truth = point - origin;
    truth.y = change.y = displacement.y = right.y = forward.y = 0;
    V error = truth - displacement;
    if (duration > 12 || norm(error) > 0.06 * duration + .04) {
      reset();
      return;
    }
    V columns[] = {displacement, right, forward, change};
    // Large residuals (for example, a foreground occlusion at an
    // endpoint) should make a smaller contribution than short chords.
    V innovation =
        truth - (displacement - right * bias.x + forward * bias.z) * scale - change * lead;
    double w = 1 / (1 + dot(innovation, innovation) / .0036);
    double a[4][5] = {};
    for (int i = 0; i < 4; i++) {
      for (int j = 0; j < 5; j++) {
        double y = dot(columns[i], j == 4 ? error : columns[j]);
        normal[i][j] = .98 * normal[i][j] + w * y;
        a[i][j] = normal[i][j];
      }
      a[i][i] += i == 0 ? .3 : i == 3 ? .015625 : 2.;
    }
    a[1][4] -= 2 * bias.x;
    a[2][4] += 2 * bias.z;
    reset();
    for (int i = 0; i < 4; i++) {
      if (!(a[i][i] > 1e-8))
        return;
      for (int j = 0; j < 4; j++)
        if (i != j) {
          double f = a[j][i] / a[i][i];
          for (int k = 0; k < 5; k++)
            a[j][k] -= f * a[i][k];
        }
    }
    // A vertical climb or hover carries almost no information about
    // horizontal speed gain. Keep the factory scale until translation
    // exceeds the noise in the anchor poses by an order of magnitude.
    double gain = normal[0][0] > .3 ? 1 + a[0][4] / a[0][0] : 1;
    V proposed = {-a[1][4] / a[1][1] / gain, bias.y, a[2][4] / a[2][2] / gain};
    double lag = a[3][4] / a[3][3];
    if (std::abs(lag) < .20 && std::abs(gain - 1) < .085 && norm(proposed) < .05) {
      bias = proposed;
      scale = gain;
      lead = lag;
      observations++;
      calibratedDistance = std::min(12., calibratedDistance + norm(truth));
    }
  }
};

// The heading zero is arbitrary, and can wander over long flights.
// Fit only its slow linear component on stationary-angle, spin-anchored
// samples. Subtract the unknown zero before unwrapping. A compass step
// or a noisy fit invalidates the correction, never a visual lock.
struct HeadingDrift {
  double start = 0, last = -1e10, zero = 0, rate = 0, meanTime = 0, meanAngle = 0;
  double tt = 0, ta = 0, aa = 0;
  int count = 0;
  void observe(double time, double yaw, Rotation body) {
    V f = body * V{0, 0, 1};
    if (!std::isfinite(yaw) || std::abs(f.y) > .2 || time - last < .5)
      return;
    double offset = yaw - std::atan2(f.x, f.z);
    double angle = std::remainder(offset - zero, 2 * std::acos(-1.));
    if (!count || time - start > 240 || std::abs(angle) > .35 ||
        (count > 8 && std::abs(angle - meanAngle - rate * (time - start - meanTime)) > .12)) {
      *this = {};
      zero = offset;
      start = time;
      angle = 0;
    }
    last = time;
    double t = time - start;
    double x = t - meanTime, y = angle - meanAngle;
    ++count;
    meanTime += x / count;
    meanAngle += y / count;
    tt += x * (t - meanTime);
    ta += x * (angle - meanAngle);
    aa += y * (angle - meanAngle);
    rate = 0;
    if (count < 32 || t < 60 || tt < 1)
      return;
    double slope = ta / tt;
    double var = std::max(0., (aa - slope * ta) / (count - 2));
    if (std::abs(slope) < .002 && var < .0004 && slope * slope * tt > 16 * var)
      rate = slope;
  }
};

// A packet carries no sampling time. The path integrated since the last
// picture fix therefore trails the camera by an unknown, possibly changing
// amount. For a reading l seconds old the last l seconds of motion are
// unseen. Their speed can differ from the newest reading by A * elapsed:
//   |error| <= |integral(r, first l) - l * r(now)| + A l^2 / 2, l <= age.
// Before l seconds have passed the whole path is unseen, and the last term
// is A (l age - age^2 / 2). Take the worst l up to the supported delay.
struct Delay {
  static constexpr double acceleration = 3.2;
  // 25...55 ms of radio plus up to 320 ms in the flight controller, and
  // the 80 ms by which Guide shifts readings towards the exposure.
  static constexpr double oldest = .375 + .08;
  // Speed comes in steps of 10 cm/s with an offset of up to 4 cm/s. On each
  // horizontal axis a reading means 9 cm/s either way. Zero is no proof of
  // rest: a draught can carry the drone off behind it for as long as it likes.
  static constexpr double band = .127;
  struct Step {
    V move, velocity;
    double duration;
  };
  std::deque<Step> steps;
  V total{};
  double age = 0;

  void add(V move, V velocity, double dt) {
    total = total + move;
    age += dt;
    steps.push_back({move, velocity, dt});
    // Only the earliest steps and the newest reading matter.
    if (steps.size() > 64) {
      steps.pop_back();
      steps.back().velocity = velocity;
    }
  }
  double bound(double waited) const {
    if (steps.empty())
      return 0;
    V now = steps.back().velocity, sum{};
    double late = oldest + (waited < .15 ? std::max(0., waited) : .15), t = 0, worst = 0;
    auto check = [&](V early, double l) {
      worst = std::max(worst, norm(early - now * l) + acceleration * l * l / 2);
    };
    for (auto &s : steps) {
      double dt = std::min(s.duration, late - t);
      if (dt <= 0)
        break;
      sum = sum + s.move * (dt / s.duration);
      t += dt;
      check(sum, t);
    }
    if (age < late)
      worst = std::max(worst, norm(total - now * age) + acceleration * age * (late - age / 2));
    return worst + band * age;
  }
};

// Keep a bounded search prior through visual dropouts. It can veto an
// implausible alias but is never a pose measurement in its own right.
struct Guide {
  HeadingDrift heading;
  bool steady = false;
  double time = -1e10, travel = 0, age = 0;
  DTPrior raw{}, previous{};
  Pose centre;
  bool valid = false;
  V zero{};
  double heightBias = 0, samples = 0, scale = 1, weight = 0;
  SpeedCalibration calibration;
  bool speedRejected = false;
  // Readings since the last fix, and since the last picture.
  Delay delay, unseen;
  double offset = 0;
  // Pictures carry `centre` along. `slid` is how far they have taken it from
  // the integral of the readings alone.
  V slid{};
  // Error bound at the last picture that placed `centre`, and the motion
  // predicted since. The speed between two pictures also bounds the next
  // step: it can only have changed by the acceleration.
  double held = 0, blind = 0, interval = 0;
  V gone{}, seen{};
  std::optional<V> pace;

  // How far the integral of the readings can be from the truth.
  double reach() const { return offset + delay.bound(time - raw.received) + .1 * travel; }
  // Largest error in `centre`. Two separate arguments, take the better.
  double lag() const {
    double step = std::min(blind * (Delay::band + Delay::acceleration * Delay::oldest),
                           unseen.bound(time - raw.received));
    if (pace)
      step = std::min(step, norm(gone - *pace * blind) + .01 +
                                Delay::acceleration * blind * (blind + interval) / 2);
    return std::min(held + step, norm(slid) + reach());
  }
  // The truth lies within reach() of the integral. Moving a position
  // into a ball that holds the truth cannot make it worse.
  V within(V p) const {
    V away = p - (centre.p - slid);
    double far = norm(away), most = reach();
    return far > most ? centre.p - slid + away * (most / far) : p;
  }
  // The part of a step that neither the last pace nor the readings explain.
  // Points to one side of a turning view can shift a camera by centimetres.
  double odd(V p) const {
    double off = norm(p - centre.p);
    if (pace)
      off = std::min(off, norm(p - seen - *pace * blind));
    return std::max(0., off - .01);
  }
  void mark(V p, double error) {
    pace.reset();
    if (blind > 0 && blind < .15 && paired)
      pace = (p - seen) * (1 / blind);
    interval = blind;
    seen = p;
    held = error;
    blind = 0;
    unseen = {};
    gone = {};
    paired = true;
  }
  bool paired = false;
  // A picture placed the camera by points that were there before it.
  void follow(V p, double error) {
    slid = slid + p - centre.p;
    centre.p = p;
    mark(p, error);
  }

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
    steady = valid &&
             std::abs(std::remainder(packet.yaw - previous.yaw, 2 * std::acos(-1.))) < .15 * dt &&
             std::abs(packet.gimbal - previous.gimbal) < .15 * dt;
    DTPrior corrected = packet;
    if (time - heading.last < 120 && dt > 0 && dt < .25)
      corrected.yaw -= heading.rate * dt;
    auto step = predict(centre, previous, corrected, dt);
    speedRejected = false;
    if (valid && !step.valid && norm(packet.velocity) < 2.3 && norm(previous.velocity) < 2.3) {
      // A bad speed sample must not reset the heading constraint. Test
      // the rotation independently. No translation or lock on this step.
      DTPrior a = previous, b = packet;
      a.velocity = b.velocity = {};
      step = predict(centre, a, b, dt);
      speedRejected = step.valid;
      calibration.active = false;
    }
    if (valid && step.valid && !speedRejected) {
      // Integrate timing only along the horizontal motion channels.
      // Pressure and the independent climb model own the vertical axis.
      Rotation a = centre.q * tilt(-previous.gimbal), b = step.camera.q * tilt(-packet.gimbal);
      V delta = (b * flip(packet.velocity) - a * flip(previous.velocity)) * calibration.lead;
      delta.y = 0;
      if (norm(delta) < .06)
        step.camera.p = step.camera.p + delta;
      calibration.add(centre.q * tilt(-previous.gimbal), step.camera.q * tilt(-packet.gimbal),
                      flip(p.velocity), dt);
    } else
      calibration.raw = flip(p.velocity);
    previous = packet;
    if (!valid || !step.valid) {
      valid = false;
      calibration.active = false;
      return {};
    }
    V arm = flip(packet.offset);
    V movement = step.camera.p - centre.p - (step.camera.q * arm - centre.q * arm);
    travel += norm(movement);
    age += dt;
    gone = gone + step.camera.p - centre.p;
    blind += dt;
    V velocity = step.camera.q * tilt(-packet.gimbal) * flip(packet.velocity);
    delay.add(movement, velocity, dt);
    unseen.add(movement, velocity, dt);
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
    const Pose registered = camera;
    auto &p = previous;
    if (steady)
      heading.observe(time, p.yaw, camera.q * tilt(-p.gimbal));
    V arm = flip(p.offset);
    V body = camera.p - camera.q * arm;
    if (norm(p.velocity) < 0.04 && (!valid || norm(centre.p - camera.p) < 0.025)) {
      double alpha = 1 / std::min(40., ++samples);
      V candidate = zero + p.velocity * (alpha / scale);
      if (calibration.observations < 1 && norm(candidate) < 0.05 && norm(p.velocity) < .025)
        zero = candidate;
    }
    // A pressure offset moves even in cruise. Update from short, gated
    // vertical innovations at each independent spin registration.
    double alpha = 1 / std::min(12., 1 + samples + weight);
    double dh = p.altitude + body.y;
    if (std::abs(dh) < 0.1 && std::abs(heightBias + dh * alpha) < 0.1)
      heightBias += dh * alpha;
    if (norm(p.velocity) < 2.3)
      calibration.fix(body, zero, scale);
    weight = calibration.observations;
    if (valid) {
      // Average the yaw innovation. Exposure jitter during fast turns
      // must not rotate subsequent legs of the path.
      Rotation dq = camera.q * centre.q.inverse();
      if (dq.w < 0)
        dq = {dq.v * (-1), -dq.w};
      camera.q = Rotation{dq.v * 0.18, dq.w} * centre.q;
      camera.p = centre.p * 0.25 + camera.p * 0.75;
    }
    offset = norm(camera.p - registered.p);
    mark(registered.p, offset);
    delay = {};
    slid = {};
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
