#include "Patch.hpp"
#include <optional>
using namespace vision;

struct Observation {
  Image image;
  Pose pose;
  Matches points;
  double time;
};

struct DTState {
  std::vector<Reference> spin;
  std::optional<Observation> last;
  std::vector<uint8_t> previous;
  V velocity{};
  Rotation turn{};
  double interval = 0, drift = 0;
};

DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
void dt_reset(DTState *s) {
  s->last.reset();
  s->velocity = {};
  s->turn = {};
  s->interval = 0;
  s->drift = 0;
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
  if (s.last) {
    auto &last = *s.last;
    double dt = time - last.time;
    Pose seed = last.pose;
    seed.p = seed.p + s.velocity * dt;
    if (s.interval > 0)
      seed.q = seed.q * Rotation{s.turn.v * std::min(1.5, dt / s.interval), s.turn.w};
    auto m = follow(last.image, last.pose, last.points, frame, seed, s.interval > 0 ? 4 : 20, 0.78);
    flow = consensus(frame.k, m, seed, false);
    if (flow.count() < 16 || flow.cells < 4 || flow.count() * 2 < int(m.size()))
      flow = {};
  }
  if (!flow.count()) {
    flow = localize(s, frame);
    if (!flow.count())
      return {};
  }
  Fit fixed = anchor(s, frame, flow.pose, error);
  if (fixed.cells >= 5 && fixed.count() >= 24 && !incompatible(fixed.pose, flow.pose)) {
    s.drift = 0;
    return fixed;
  }
  s.drift += 0.009;
  return flow;
}
} // namespace

DTResult dt_track(DTState *s, DTLens l, const uint8_t *y, double time) {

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
  if (light < 26 * frame.pixels.size() || (comparable && change * 4 < frame.pixels.size())) {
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
  if (s->last) {
    auto &prev = *s->last;
    double dt = time - prev.time;
    V delta = fit.pose.p - prev.pose.p;
    Rotation turn = prev.pose.q.inverse() * fit.pose.q;
    if (norm(delta) > 0.06 + 2 * dt || norm(turn.v) > 0.05 + 1.6 * dt) {
      dt_reset(s);
      return {};
    }
    if (turn.w < 0)
      turn = {turn.v * (-1), -turn.w};
    s->turn = turn;
    s->velocity = delta * (1 / dt);
    s->interval = dt;
  }
  error = 0.014 + error + fit.rms * 0.012 + s->drift;
  double confidence = std::min({0.96, fit.count() / 50., fit.cells / 8., 0.05 / error});
  int count = fit.count();
  s->last = Observation{std::move(frame), fit.pose, std::move(fit.inliers), time};
  return {fit.pose.ar(), error, confidence, count};
}
