#include "Motion.hpp"
#include <optional>
using namespace vision;

struct DTState {
  std::vector<Reference> spin;
  Window window;
  std::optional<Observation> last;
  std::vector<uint8_t> previous;
  V velocity{}, cameraVelocity{};
  Rotation turn{};
  Guide guide;
  bool ephemeral = false;
  double disagreement = 0;
  double lastSearch = -1e10;
  std::optional<Observation> pair;
  double interval = 0, drift = 0, retention = 1, spinError = 0;
};

DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
static void loseTracks(DTState *s) {
  s->last.reset();
  s->window = {};
  s->velocity = s->cameraVelocity = {};
  s->turn = {};
  s->interval = 0;
  s->drift = 0;
  if (!s->guide.valid)
    s->spinError = 0;
}

// A rejected input or physically impossible output must also discard
// any motion prior updated from that frame. Optical losses alone leave
// the independent telemetry prediction available for subsequent search.
void dt_reset(DTState *s) {
  s->guide = {};
  s->pair.reset();
  s->disagreement = 0;
  loseTracks(s);
}

int dt_add(DTState *s, DTLens l, const uint8_t *y, DTLens dl, const float *depth, DTPose ar,
           double uncertainty) {
  Pose pose(ar);
  Image frame(l, y);
  auto points = lift(frame.corners(), frame.k, Camera(dl), depth, pose);
  if (points.size() < 12)
    return 0;
  s->spin.push_back({pose, std::move(points), uncertainty, std::move(frame)});
  return 1;
}

namespace {
bool incompatible(Pose a, Pose b) {
  return norm(a.p - b.p) > 0.15 || norm((a.q.inverse() * b.q).v) > 0.08;
}

// Compare every plausible place before acquiring or recovering lock. A
// prediction can narrow local search, but cannot resolve a global tie.
Fit localize(const DTState &s, const Image &frame) {
  auto live = frame.corners();
  if (live.size() < 20)
    return {};
  std::vector<Fit> fits;
  int best = 0;
  // A heading prior can rule out a search early, never settle a
  // tie. If a candidate survives, check the rest of the spin as well.
  for (int pass = 0; pass < (s.guide.valid ? 2 : 1); pass++) {
    if (pass == 1 && fits.empty())
      return {};
    for (auto &ref : s.spin) {
      bool nearby = norm((s.guide.centre.q.inverse() * ref.pose.q).v) < 0.53;
      if (s.guide.valid && nearby != (pass == 0))
        continue;
      Matches m = associate(ref, live);
      Fit fit = consensus(frame.k, m, ref.pose, true);
      if (fit.count() < 10 || fit.cells < 4 || fit.count() * 3 < int(m.size()))
        continue;
      if (fits.empty() || fit.count() > fits[best].count())
        best = int(fits.size());
      fits.push_back(std::move(fit));
    }
  }
  if (fits.empty())
    return {};
  auto &fit = fits[best];
  for (auto &other : fits) {
    if (other.count() * 2 >= fit.count() && incompatible(other.pose, fit.pose)) {
      return {};
    }
  }
  if (fit.cells < 5 || fit.count() < 14)
    return {};
  // A physically reflected alternative is evidence of a mirror or
  // bilateral symmetry. Do not assign handedness by vote.
  auto reflected = frame.corners(true);
  for (auto &f : reflected)
    f.pixel.x = frame.k.w - 1 - f.pixel.x;
  auto flipped = frame.k;
  flipped.cx = frame.k.w - 1 - flipped.cx;
  for (auto &ref : s.spin) {
    auto m = associate(ref, reflected);
    if (int(m.size()) * 2 < fit.count())
      continue;
    auto mirror = consensus(flipped, m, ref.pose, true);
    if (mirror.cells >= 4 && mirror.count() * 2 >= fit.count())
      return {};
  }
  return fit;
}

// Reproject fixed, metric landmarks every frame. A view coming back into
// sight closes the loop even if none of the original tracks survived.
Fit anchor(const DTState &s, const Image &frame, Pose seed, double &error, int radius = 4) {
  std::vector<std::pair<double, int>> order;
  for (int i = 0; i < int(s.spin.size()); i++) {
    auto &ref = s.spin[i];
    double angle = norm((ref.pose.q.inverse() * seed.q).v);
    if (angle < 0.45)
      order.emplace_back(angle + 0.04 * norm(ref.pose.p - seed.p), i);
  }
  std::sort(order.begin(), order.end());
  Matches all;
  for (int i = 0; i < std::min(2, int(order.size())); i++) {
    auto &ref = s.spin[order[i].second];
    Matches source;
    for (auto &p : ref.points)
      source.push_back({p.point, p.pixel});
    auto m = follow(ref.image, ref.pose, source, frame, seed, radius, 0.77);
    if (!m.empty())
      error = std::max(ref.uncertainty, error);
    all.insert(all.end(), m.begin(), m.end());
  }
  return consensus(frame.k, all, seed, false);
}

// Under quick yaw constant image velocity is a poor seed. Relative heading
// and body speed predict the approximate flow. The same PnP consensus is
// required whether or not the prediction is available.
Fit update(DTState &s, const Image &frame, double time, double &error, Prediction guess) {
  Fit flow;
  s.retention = 1;
  s.ephemeral = false;
  auto agrees = [&](Pose p) {
    return !guess.valid ||
           (norm(p.p - guess.camera.p) < 0.08 + std::min(0.48, s.guide.uncertainty() * 2) &&
            norm((guess.camera.q.inverse() * p.q).v) < 0.055 + std::min(0.08, s.guide.age * 0.002));
  };
  if (s.last) {
    auto &last = *s.last;
    double dt = time - last.time;
    Pose seed = last.pose;
    seed.p = seed.p + s.cameraVelocity * dt;
    if (s.interval > 0)
      seed.q = seed.q * Rotation{s.turn.v * std::min(1.5, dt / s.interval), s.turn.w};
    if (guess.valid)
      seed = guess.camera;
    const double turn = norm((seed.q.inverse() * last.pose.q).v);
    int radius = guess.valid ? (turn > 0.02 ? 14 : 6) : (s.interval > 0 ? 4 : 20);
    // Bound search work even on a near wall packed with corners.
    size_t stride = std::max(size_t(1), (last.points.size() + 179) / 180);
    Matches source;
    int expected = 0;
    for (size_t i = 0; i < last.points.size(); i += stride) {
      auto &point = last.points[i];
      V p = seed.local(point.point);
      if (p.z > 0.2 && frame.k.inside(frame.k.project(p), radius + 8)) {
        source.push_back(point);
        expected++;
      }
    }
    auto m = follow(last.image, last.pose, source, frame, seed, radius, 0.78);
    flow = consensus(frame.k, m, seed, false);
    s.retention = std::min(1., flow.count() / double(std::max(1, expected)));
    if (!agrees(flow.pose) || flow.count() < 16 || flow.cells < 4 ||
        flow.count() * 2 < int(m.size()))
      flow = {};
  }
  auto lock = [&](Pose seed, int radius) -> Fit {
    auto fixed = anchor(s, frame, seed, error, radius);
    if (fixed.cells < 5 || fixed.count() < 24 || incompatible(fixed.pose, seed) ||
        !agrees(fixed.pose))
      return {};
    // A lone cluster of chance correlations near the search seed can
    // mimic small motion on repeated surfaces. Require clean residuals.
    if (guess.valid && (fixed.rms > 1.48 || (s.guide.age > 1 && fixed.count() < 36)))
      return {};
    if (guess.valid) {
      // Short baseline PnP is noisy in the direction of the optical
      // axis. Fuse a bounded fraction of the independent prediction
      // only when both measurements already agree.
      V offset = guess.camera.p - fixed.pose.p;
      if (norm(offset) < 0.08)
        fixed.pose.p = fixed.pose.p + offset * 0.18;
    }
    s.drift = 0;
    s.spinError = error;
    return fixed;
  };
  if (flow.count() || guess.valid) {
    auto fixed = lock(flow.count() ? flow.pose : guess.camera, flow.count() ? 4 : 10);
    if (fixed.count())
      return fixed;
  }
  if (!flow.count() &&
      (!guess.valid || (s.last && !s.last->points.empty()) || time - s.lastSearch > 0.45)) {
    s.lastSearch = time;
    auto global = localize(s, frame);
    // A stuck compass or gimbal must not veto an otherwise well
    // constrained rotation in place. Require independent global matches
    // and a physically plausible step from the last visual pose.
    if (guess.valid && s.last && global.count() >= 40 && global.cells >= 6 &&
        norm(global.pose.p - s.last->pose.p) < 0.08 &&
        norm((s.last->pose.q.inverse() * global.pose.q).v) < 0.08 &&
        norm(global.pose.p - guess.camera.p) < 0.08 && !agrees(global.pose)) {
      guess.valid = false;
      s.guide.valid = false;
    }
    if (global.count() && agrees(global.pose)) {
      if (s.last)
        s.retention = 0.35;
      auto fixed = lock(global.pose, 4);
      if (fixed.count())
        return fixed;
      if (!guess.valid)
        flow = global;
    }
  }
  error = std::max(error, s.spinError);
  if (!guess.valid) {
    s.drift += 0.009;
    return flow;
  }
  s.drift = s.guide.uncertainty();
  if (s.drift > 0.14)
    return {};
  if (flow.count() && norm(flow.pose.p - guess.camera.p) < 0.055) {
    flow.pose.p = flow.pose.p * 0.7 + guess.camera.p * 0.3;
    return flow;
  }
  if (!s.pair || time - s.pair->time > 0.24)
    return {};
  s.ephemeral = true;
  return relativeMotion(*s.pair, frame, guess.camera);
}
} // namespace

DTResult dt_track(DTState *s, DTLens l, const uint8_t *y, double time, DTPrior prior, float *depth,
                  int width, int height) {
  Image frame(l, y);
  if (s->last && (time - s->last->time > 0.4 || time - s->last->time < 0.001))
    loseTracks(s);
  auto guess = s->guide.advance(prior, time);
  uint64_t light = 0, change = 0;
  bool comparable = s->previous.size() == frame.pixels.size();
  for (size_t i = 0; i < frame.pixels.size(); i++) {
    light += frame.pixels[i];
    if (comparable)
      change += std::abs(frame.pixels[i] - s->previous[i]);
  }
  if (frame.periodic() || light < 26 * frame.pixels.size() ||
      (comparable && change * 4 < frame.pixels.size())) {
    loseTracks(s);
    s->pair.reset();
    return {};
  }
  s->previous = frame.pixels;
  double error = 0;
  auto fit = update(*s, frame, time, error, guess);
  if (guess.valid)
    s->pair = Observation{frame, guess.camera, {}, time};
  else
    s->pair.reset();
  if (!fit.count() || s->drift > 0.14) {
    loseTracks(s);
    return {};
  }
  if (!s->ephemeral)
    s->window.adjust(frame, fit);
  // Gimbal is a rotation about body right, never the drone's own yaw.
  // Accept only if undoing it leaves a plausible upright airframe.
  Pose body = fit.pose;
  V arm = fit.pose.q * flip(prior.offset);
  bool pitchValid = false;
  if (std::isfinite(prior.gimbal)) {
    double a = -0.5 * prior.gimbal;
    Rotation q = fit.pose.q * Rotation{{std::sin(a), 0, 0}, std::cos(a)};
    V forward = q * V{0, 0, 1}, down = q * V{0, 1, 0};
    if (down.y > 0.86 &&
        (!std::isfinite(prior.pitch) || std::abs(forward.y + std::sin(prior.pitch)) < 0.16)) {
      body.q = q;
      pitchValid = true;
    }
  }
  if (s->last) {
    auto &prev = *s->last;
    double dt = time - prev.time;
    V swing = arm - prev.pose.q * flip(prior.offset);
    V delta = fit.pose.p - prev.pose.p - swing;
    Rotation turn = prev.pose.q.inverse() * fit.pose.q;
    if (norm(delta) > 0.06 + 2 * dt || norm(turn.v) > 0.05 + 1.6 * dt) {
      loseTracks(s);
      return {};
    }
    if (turn.w < 0)
      turn = {turn.v * (-1), -turn.w};
    s->turn = turn;
    V visual = delta * (1 / dt);
    // Gate against the visual solution first. Even a plausible bad packet
    // can move the vertical estimate by at most 4 mm.
    double altitude = -prior.altitude - (fit.pose.p.y - arm.y);
    if (std::abs(altitude) < 0.1)
      fit.pose.p.y += 0.04 * altitude;
    V speed = body.q * flip(prior.velocity);
    if (norm(speed - visual) < 0.6)
      visual = visual * 0.8 + speed * 0.2;
    s->velocity = s->interval > 0 ? s->velocity * 0.35 + visual * 0.65 : visual;
    s->cameraVelocity = s->velocity + swing * (1 / dt);
    s->interval = dt;
  }
  // Directional high-frequency content catches one-axis smear. The
  // retention and reprojection terms respond to partial occlusion even
  // with hundreds of corners on the remaining wall.
  double gx = 0, gy = 0;
  int w = frame.k.w;
  for (int j = 1; j < frame.k.h; j += 3)
    for (int i = 1; i < w; i += 3) {
      auto p = frame.pixels.data() + j * w + i;
      gx += std::abs(p[0] - p[-1]);
      gy += std::abs(p[0] - p[-w]);
    }
  double detail = std::min(1., std::min(gx, gy) * 9 / (2.5 * frame.pixels.size()));
  double quality = detail * (0.55 + 0.45 * s->retention) / (1 + 0.16 * fit.rms * fit.rms);
  const double spinSigma = error;
  // Range uncertainty projects into position in metres. Limit the
  // effective sample count because adjacent rays share depth bias.
  double range = 0;
  for (const auto &m : fit.inliers)
    range += fit.pose.local(m.point).z;
  range /= fit.count();
  double geometry =
      range * (spinSigma + fit.rms / frame.k.fx) / std::sqrt(std::max(1., fit.cells / 2.));
  // A small reprojection RMS can hide a large translation when
  // orientation and translation are correlated, e.g. through a doorway.
  // Keep the disagreement with the independent motion integral until
  // several observations agree, even if registration reset the drift.
  if (guess.valid && s->drift == 0) {
    double innovation = norm(fit.pose.p - guess.camera.p);
    s->disagreement = std::max(0.8 * s->disagreement, std::min(0.15, innovation));
  } else if (!guess.valid)
    s->disagreement = 0;
  error = 0.008 + geometry + s->drift + 0.025 * (1 - quality);
  if (guess.valid) {
    double lever = std::max(0., range - 2.) * fit.rms / frame.k.fx;
    error = std::hypot(error, s->disagreement) + lever;
  }
  double confidence = std::min({0.96, fit.count() / 50., fit.cells / 8., 0.05 / error});
  confidence *= quality;
  if (s->ephemeral)
    confidence = std::min(confidence, 0.35);
  if (s->drift == 0) {
    s->guide.observe(fit.pose);
    if (s->pair)
      s->pair->pose = s->guide.centre;
  }
  body.p = fit.pose.p - arm;
  if (!pitchValid && (body.q * V{0, 1, 0}).y < 0.86)
    confidence = 0;
  int count = fit.count();
  if (s->ephemeral)
    fit.inliers.clear();
  s->last = Observation{std::move(frame), fit.pose, std::move(fit.inliers), time};
  double relative = 0;
  if (confidence > 0.5) {
    relative = s->window.measure(*s->last, depth, width, height, spinSigma);
    s->window.append(*s->last);
  }
  return {fit.pose.ar(), error,     confidence,        count,
          relative,      body.ar(), flip(s->velocity), s->interval > 0 && norm(s->velocity) < 3};
}
