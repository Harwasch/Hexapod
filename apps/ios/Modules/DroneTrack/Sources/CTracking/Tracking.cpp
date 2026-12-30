#include "Stereo.hpp"
#include <optional>
using namespace vision;

struct DTState {
  std::vector<Reference> spin;
  Window window;
  std::optional<Observation> last;
  std::vector<uint8_t> previous;
  V velocity{}, cameraVelocity{};
  Rotation turn{};
  double interval = 0, drift = 0, retention = 1, spinError = 0;
};

DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
void dt_reset(DTState *s) {
  s->last.reset();
  s->window = {};
  s->velocity = s->cameraVelocity = {};
  s->turn = {};
  s->interval = 0;
  s->drift = 0;
  s->spinError = 0;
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
  for (auto &ref : s.spin) {
    Matches m = associate(ref, live);
    Fit fit = consensus(frame.k, m, ref.pose, true);
    if (fit.count() < 10 || fit.cells < 4 || fit.count() * 3 < int(m.size()))
      continue;
    if (fits.empty() || fit.count() > fits[best].count())
      best = int(fits.size());
    fits.push_back(std::move(fit));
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
Fit anchor(const DTState &s, const Image &frame, Pose seed, double &error) {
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
    auto m = follow(ref.image, ref.pose, source, frame, seed, 4, 0.77);
    if (!m.empty())
      error = std::max(ref.uncertainty, error);
    all.insert(all.end(), m.begin(), m.end());
  }
  return consensus(frame.k, all, seed, false);
}

Fit update(DTState &s, const Image &frame, double time, double &error) {
  Fit flow;
  s.retention = 1;
  if (s.last) {
    auto &last = *s.last;
    double dt = time - last.time;
    Pose seed = last.pose;
    seed.p = seed.p + s.cameraVelocity * dt;
    if (s.interval > 0)
      seed.q = seed.q * Rotation{s.turn.v * std::min(1.5, dt / s.interval), s.turn.w};
    auto m = follow(last.image, last.pose, last.points, frame, seed, s.interval > 0 ? 4 : 20, 0.78);
    flow = consensus(frame.k, m, seed, false);
    // Measure disappearing support before replacing it with newly
    // observed landmarks. Occlusion and inconsistent motion both count.
    int expected = 0;
    for (auto &point : last.points) {
      V p = seed.local(point.point);
      if (p.z > 0.2 && frame.k.inside(frame.k.project(p), 12))
        expected++;
    }
    s.retention = std::min(1., flow.count() / double(std::max(1, expected)));
    if (flow.count() < 16 || flow.cells < 4 || flow.count() * 2 < int(m.size()))
      flow = {};
  }
  if (!flow.count()) {
    flow = localize(s, frame);
    if (s.last)
      s.retention = 0.35;
    if (!flow.count())
      return {};
  }
  Fit fixed = anchor(s, frame, flow.pose, error);
  if (fixed.cells >= 5 && fixed.count() >= 24 && !incompatible(fixed.pose, flow.pose)) {
    s.drift = 0;
    s.spinError = error;
    return fixed;
  }
  error = std::max(error, s.spinError);
  s.drift += 0.009;
  return flow;
}
} // namespace

DTResult dt_track(DTState *s, DTLens l, const uint8_t *y, double time, DTPrior prior, float *depth,
                  int width, int height) {
  Image frame(l, y);
  if (s->last && (time - s->last->time > 0.4 || time - s->last->time < 0.001))
    dt_reset(s);
  uint64_t light = 0, change = 0;
  bool comparable = s->previous.size() == frame.pixels.size();
  for (size_t i = 0; i < frame.pixels.size(); i++) {
    light += frame.pixels[i];
    if (comparable)
      change += std::abs(frame.pixels[i] - s->previous[i]);
  }
  if (frame.periodic() || light < 26 * frame.pixels.size() ||
      (comparable && change * 4 < frame.pixels.size())) {
    dt_reset(s);
    return {};
  }
  s->previous = frame.pixels;
  double error = 0;
  auto fit = update(*s, frame, time, error);
  if (!fit.count() || s->drift > 0.14) {
    dt_reset(s);
    return {};
  }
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
      dt_reset(s);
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
  error = 0.008 + geometry + s->drift + 0.025 * (1 - quality);
  double confidence = std::min({0.96, fit.count() / 50., fit.cells / 8., 0.05 / error});
  confidence *= quality;
  body.p = fit.pose.p - arm;
  if (!pitchValid && (body.q * V{0, 1, 0}).y < 0.86)
    confidence = 0;
  int count = fit.count();
  s->last = Observation{std::move(frame), fit.pose, std::move(fit.inliers), time};
  double relative = 0;
  if (confidence > 0.5) {
    relative = s->window.measure(*s->last, depth, width, height, spinSigma);
    s->window.append(*s->last);
  }
  return {fit.pose.ar(), error,     confidence,        count,
          relative,      body.ar(), flip(s->velocity), s->interval > 0 && norm(s->velocity) < 3};
}
