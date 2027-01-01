#include "Chain.hpp"
#include "Field.hpp"
#include "Pad.hpp"
#include "Pivot.hpp"
#include "Place.hpp"
#include "Search.hpp"
#include "Survey.hpp"
#include "Tilt.hpp"
using namespace vision;

struct DTState {
  std::vector<Reference> spin;
  Window window;
  // Save up to two seconds of unused map bandwidth for a short
  // baseline opportunity. Optical resets cannot replenish the bucket.
  double depthCredit = 0, creditTime = -1;
  Field field;
  Pad pad;
  Survey survey;
  bool usablePicture = false;
  std::optional<Observation> last;
  std::vector<uint8_t> previous;
  V velocity{}, cameraVelocity{};
  Rotation turn{};
  Guide guide;
  double candidateTime = -1e10;
  bool recovering = false;
  std::optional<Pose> trusted;
  double proposedTime = -1e10;
  double yawZero = 0, yawTime = -1e10;
  Pose proposal;
  V candidateCorrection{};
  Chain chain;
  PlaceSearch place;
  int columnIndex = 4;
  double columnTime = -1e10;
  Pose columnPose;
  std::optional<Registration> search;
  Local local;
  bool retry = false;
  bool mapped = false, pivoted = false, control = false;
  double lastAnchor = -1e10;
  bool ephemeral = false;
  double disagreement = 0, triangulatedSigma = 0, influence = 1;
  double lastSearch = -1e10;
  double geometry = 0, qualityPenalty = 0, differential = 0;
  bool precise = false;
  int consecutive = 0;
  std::optional<Observation> pair;
  double interval = 0, drift = 0, retention = 1, spinError = 0;
};

DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
static void loseTracks(DTState *s) {
  s->last.reset();
  s->consecutive = 0;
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
  s->recovering = false;
  s->trusted.reset();
  s->yawTime = -1e10;
  s->proposedTime = -1e10;
  s->candidateTime = -1e10;
  s->field = {};
  s->retry = false;
  s->chain = {};
  s->place = {};
  s->columnTime = -1e10;
  s->search.reset();
  s->pair.reset();
  s->disagreement = 0;
  loseTracks(s);
}

int dt_add(DTState *s, DTLens l, const uint8_t *y, DTLens dl, const float *depth, DTPose ar,
           double uncertainty, double bound, double time) {
  Pose pose(ar);
  Image frame(l, y);
  s->survey.add(frame, pose, Camera(dl), depth, time, bound);
  auto points = lift(frame.corners(), frame.k, Camera(dl), depth, pose);
  if (points.size() < 12)
    return 0;
  s->spin.push_back({pose, std::move(points), uncertainty, std::move(frame), bound});
  return 1;
}

DTSurvey dt_survey(const DTState *s) { return s->survey.stats; }

int dt_prepare(DTState *s, DTPose launch, DTVec offset, DTLens lens) {
  s->pad = {};
  Pose camera(launch);
  camera.p = camera.world(flip(offset));
  auto result = s->pad.prepare(s->spin, Pose(launch), flip(offset), Camera(lens));
  s->survey.prepare(s->spin, camera, Camera(lens), result != 0);
  if (result && s->survey.ready) {
    s->pad.bound = s->survey.bound;
    return 0;
  }
  return result;
}

namespace {
bool incompatible(Pose a, Pose b) {
  return norm(a.p - b.p) > 0.15 || norm((a.q.inverse() * b.q).v) > 0.08;
}

// If a direct spin fit recovers the *same* previously verified view,
// also resect two disjoint sets of surveyed features. No nearby motion
// prior or archived flight point may stand in for either solution.
bool sameControl(const Image &frame, const Fit &fit, Pose trusted) {
  if (fit.count() < 64 || norm(fit.pose.p - trusted.p) > .035 ||
      norm((fit.pose.q.inverse() * trusted.q).v) > .025)
    return false;
  Matches groups[2];
  bool used[48 * 27] = {};
  for (const auto &m : fit.inliers) {
    if (m.scaleSigma > 0 || m.birth >= 0 || !frame.k.inside(m.pixel, 1))
      continue;
    int x = int(48 * m.pixel.x / frame.k.w), y = int(27 * m.pixel.y / frame.k.h);
    if (!used[x + 48 * y]) {
      groups[(x + y) % 2].push_back(m);
      used[x + 48 * y] = true;
    }
  }
  for (auto &group : groups) {
    auto check = consensus(frame.k, group, trusted, false);
    if (check.count() < 32 || check.cells < 6 || check.rms > 1.25 ||
        check.count() * 4 < 3 * int(group.size()) || norm(check.pose.p - fit.pose.p) > .015 ||
        norm((check.pose.q.inverse() * fit.pose.q).v) > .005)
      return false;
  }
  return true;
}

Fit localize(DTState &s, const Image &frame, double time) {
  if (!s.search)
    s.search.emplace(frame, s.guide.previous, time);
  auto &audit = s.chain.audit;
  audit.attempted++;
  auto cursor = s.search->cursor;
  // Leave headroom for local matching during recovery.
  int budget = 16;
  if (s.spin.size() > 8) {
    if (s.guide.valid)
      budget = 8;
    else if (!std::isfinite(s.guide.previous.yaw))
      budget = 12; // Leave room for visual rotation and dense verification.
  }
  if (s.search->cursor == 0 && !s.retry && !s.chain.connected &&
      std::isfinite(s.guide.previous.yaw) && s.spin.size() > 8)
    s.search->paired = budget / 2;
  auto complete = s.search->advance(s.spin, budget);
  audit.compared += int(s.search->cursor - cursor);
  if (!complete) {
    // While acquiring with heading, prefer a new exposure to spending
    // several more frames on a strong but ambiguous provisional match.
    // Always complete the next sweep so an early mirror cannot starve
    // a stronger correct view later in a large spin.
    if (s.search->paired && s.search->blocked()) {
      s.search.reset();
      s.retry = true;
    }
    return {};
  }
  s.retry = false;
  auto fit = s.search->finish(s.spin, frame, s.guide.previous, time);
  audit.candidates += int(s.search->fits.size());
  audit.support = s.search->support;
  audit.fresh = fit.count();
  const bool sliced = time > s.search->time;
  s.search.reset();
  // Do not skip the exposure at the end of an unsuccessful sweep.
  // During the initial turn this can be the only picture aligned with
  // the next reference. Start its descriptor pass on the next call.
  if (sliced && !fit.count() && !s.guide.valid && !s.chain.connected &&
      std::isfinite(s.guide.previous.yaw))
    s.search.emplace(frame, s.guide.previous, time);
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
  size_t split = 0;
  for (int i = 0; i < std::min(2, int(order.size())); i++) {
    auto &ref = s.spin[order[i].second];
    Matches source;
    const size_t n = std::min<size_t>(ref.points.size(), radius == 4 ? 340 : 200);
    for (size_t j = 0; j < n; j++) {
      auto &p = ref.points[j * ref.points.size() / n];
      source.push_back({p.point, p.pixel});
    }
    auto m = follow(ref.image, ref.pose, source, frame, seed, radius, 0.77);
    if (!m.empty())
      error = std::max(ref.uncertainty, error);
    all.insert(all.end(), m.begin(), m.end());
    if (!i)
      split = all.size();
  }
  Fit fit = consensus(frame.k, all, seed, false);
  if (split < 16 || all.size() - split < 16 || fit.count() < 60 || fit.cells < 8 || fit.rms > 1.15)
    return fit;
  // Check each contributing key independently. Consistency of the
  // combined fit alone cannot distinguish duplicate/one-sided views.
  auto &a = s.spin[order[0].second], &b = s.spin[order[1].second];
  if (norm(a.pose.p - b.pose.p) < .06 || !(a.bound <= .05 && b.bound <= .05))
    return fit;
  double common = 0;
  for (int i = 0; i < 2; ++i) {
    const auto &key = i ? b : a;
    unsigned cells = 0;
    Matches support;
    for (size_t j = i ? split : 0; j < (i ? all.size() : split); ++j) {
      const auto &m = all[j];
      auto local = fit.pose.local(m.point);
      if (local.z < .15 || frame.k.project(local).squared(m.pixel) > 4)
        continue;
      support.push_back(m);
      int cell = int(4 * m.pixel.x / frame.k.w) + 4 * int(3 * m.pixel.y / frame.k.h);
      if (cell >= 0 && cell < 12)
        cells |= 1u << cell;
    }
    Pose check = fit.pose;
    if (support.size() < 16 || __builtin_popcount(cells) < 5 ||
        !refine(check, frame.k, support, 3, 2))
      return fit;
    double separation = norm(check.p - fit.pose.p);
    if (separation > .02 || norm((check.q.inverse() * fit.pose.q).v) > .005)
      return fit;
    // A scale perturbation about the key leaves its pixel unchanged.
    // It shifts this camera by baseline * scale, not range * scale.
    // Keep the larger full shared term, even for hundreds of inliers.
    fit.separation = std::max(fit.separation, separation);
    double scale = norm(key.pose.p - fit.pose.p) * key.uncertainty;
    common = std::max(common, key.bound / 3 + scale + separation);
  }
  fit.surveyed = common;
  return fit;
}

// On final descent the floor expands rapidly. Warp each independent
// phone patch into the live camera using the measured landmark height.
// A flat-floor assumption is only a search hypothesis. The original
// metric 3D points, spatial spread and upright checks still decide PnP.
Fit descent(const DTState &s, const Image &frame, Pose seed, double &error) {
  Matches matches;
  int tried = 0;
  for (const auto &ref : s.spin) {
    if (norm((ref.pose.q.inverse() * seed.q).v) > .42 || norm(ref.pose.p - seed.p) > 3)
      continue;
    auto n = std::min<size_t>(ref.points.size(), 300);
    for (size_t j = 0; j < n; j++) {
      V point = ref.points[j * ref.points.size() / n].point;
      V q = seed.local(point);
      if (q.z < .3 || point.y - seed.p.y < .6 * norm(q))
        continue;
      auto p = frame.k.project(q);
      if (!frame.k.inside(p, 18))
        continue;
      auto patch = planePatch(ref, point, seed, frame.k, p);
      if (patch.find(frame, p, 8, .82)) {
        matches.push_back({point, p});
        error = std::max(error, ref.uncertainty);
      }
      if (++tried >= 600)
        break;
    }
    if (tried >= 600)
      break;
  }
  auto fit = consensus(frame.k, matches, seed, false);
  if (fit.count() < 24 || fit.count() * 2 < int(matches.size()) || fit.cells < 5 ||
      fit.rms > 1.48 || norm(fit.pose.p - seed.p) > .07 ||
      norm((fit.pose.q.inverse() * seed.q).v) > .04)
    return {};
  return fit;
}

// When a climb leaves only the lower strip of a spin camera in view,
// a second spin camera often sees the same ground nearly head-on.
// Gather both foreshortened ground and ordinary patches across bearings.
// Deduplicate in the live image so one patch never votes twice.
Fit terrain(DTState &s, const Image &frame, Pose seed, Pose prediction, double &error) {
  bool used[60 * 34] = {};
  Matches m;
  int budget = 640;
  double common = 0, scaleError = 0;
  for (const auto &r : s.spin) {
    if (!std::isfinite(r.bound) || norm((r.pose.q.inverse() * seed.q).v) > .60)
      continue;
    for (const auto &f : r.points) {
      V q = seed.local(f.point);
      if (q.z < .25)
        continue;
      auto u = frame.k.project(q);
      if (!frame.k.inside(u, 12))
        continue;
      if (--budget < 0)
        break;
      double scale = r.image.k.fx * q.z / (frame.k.fx * r.pose.local(f.point).z);
      bool ok = f.point.y - seed.p.y > .5 &&
                planePatch(r, f.point, seed, frame.k, u).find(frame, u, 4, .80);
      if (!ok && scale > .4 && scale < 2.5)
        ok = Patch(r.image, f.pixel, scale).find(frame, u, 4, .80);
      if (!ok)
        continue;
      auto &seen = used[int(u.y * 34 / frame.k.h) * 60 + int(u.x * 60 / frame.k.w)];
      if (seen)
        continue;
      seen = true;
      m.push_back({f.point, u});
      common = std::max(common, r.bound / 3);
      scaleError = std::max(scaleError, r.uncertainty);
    }
    if (budget < 0)
      break;
  }
  auto f = consensus(frame.k, m, seed, false);
  if (f.rms > 1 && f.count() >= 32) {
    Matches clean;
    for (auto &p : f.inliers) {
      auto q = f.pose.local(p.point);
      if (q.z > .2 && frame.k.project(q).squared(p.pixel) <= 4)
        clean.push_back(p);
    }
    auto fine = consensus(frame.k, clean, f.pose, false);
    if (fine.count() >= 32 && fine.cells >= 6 && 4 * fine.count() >= 3 * int(m.size()) &&
        fine.rms < f.rms && norm(fine.pose.p - f.pose.p) < .025)
      f = std::move(fine);
  }
  if (f.count() < 24 || f.cells < 5 || f.count() * 4 < 3 * int(m.size()) || f.rms > 1.25 ||
      norm(f.pose.p - seed.p) > .07 || norm((f.pose.q.inverse() * seed.q).v) > .035 ||
      norm(f.pose.p - prediction.p) > .07 || norm((f.pose.q.inverse() * prediction.q).v) > .035)
    return {};
  // Retention against the fixed map when the last frame has rotated
  // away. Retain the complete shared survey pose uncertainty.
  s.retention = std::max(s.retention, f.count() / double(m.size()));
  s.triangulatedSigma = common;
  s.spinError = error = scaleError;
  s.drift = 0;
  return f;
}

// When the pad was last seen from above or a return is in progress,
// also test the surveyed launch column. The pressure sample supplies
// a *search interval* around the quantized height. No correspondence
// or metric coordinate comes from the pressure sensor.
Fit launchColumn(DTState &s, const Image &frame, double now, double &error) {
  const auto &p = s.guide.previous;
  if (!s.trusted || s.last || !s.pad.ready || !std::isfinite(p.altitude) || !std::isfinite(p.yaw) ||
      !std::isfinite(p.gimbal) || s.yawTime < 0)
    return {};
  auto launch = s.pad.launch.p;
  auto from = s.trusted->p - launch;
  if (!p.landing && (std::hypot(from.x, from.z) > .45 || now - s.yawTime > 10))
    return {};
  if (p.altitude + launch.y < .35 || p.altitude + launch.y > 4.5)
    return {};
  // Spend one hypothesis on each exposure. A promising match must
  // repeat on a fresh picture before the pose can leave this function.
  bool repeat = now > s.columnTime && now - s.columnTime <= .35;
  constexpr double shifts[] = {0, .05, -.05, .10, -.10};
  int slot = repeat ? s.columnIndex : (s.columnIndex + 1) % 5;
  s.columnIndex = slot;
  double yaw = p.yaw + s.yawZero;
  Pose seed;
  seed.q = Rotation{{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)} * tilt(p.gimbal);
  seed.p = launch;
  seed.p.y = -p.altitude + shifts[slot];
  seed.p = seed.world(flip(p.offset));
  double sigma = 0;
  auto oldDrift = s.drift, oldSpin = s.spinError, oldRetention = s.retention;
  ++s.chain.audit.column;
  auto match = terrain(s, frame, seed, seed, sigma);
  if (!match.count())
    return {};
  V body = match.pose.p - match.pose.q * flip(p.offset);
  if (match.count() < 32 || match.cells < 6 || std::abs(body.y + p.altitude) > .14 ||
      norm(match.pose.p - seed.p) > .05) {
    s.triangulatedSigma = 0;
    s.drift = oldDrift;
    s.spinError = oldSpin;
    s.retention = oldRetention;
    return {};
  }
  double dt = now - s.columnTime;
  bool confirmed = repeat && norm(s.columnPose.p - match.pose.p) < .045 + dt * 1.5 &&
                   norm((s.columnPose.q.inverse() * match.pose.q).v) < .025 + dt;
  s.columnTime = now;
  s.columnPose = match.pose;
  if (!confirmed) {
    s.triangulatedSigma = 0;
    s.drift = oldDrift;
    s.spinError = oldSpin;
    s.retention = oldRetention;
    return {};
  }
  s.columnTime = -1e10;
  error = sigma;
  s.control = true;
  return match;
}

// Under quick yaw constant image velocity is a poor seed. Relative heading
// and body speed predict the approximate flow. The same PnP consensus is
// required whether or not the prediction is available.
Fit update(DTState &s, const Image &frame, double time, double &error, Prediction &input) {
  auto guess = input;
  Fit flow;
  s.retention = 1;
  s.ephemeral = false;
  s.mapped = s.pivoted = s.control = false;
  s.local = {};
  s.triangulatedSigma = 0;
  s.influence = 1;
  if (!s.pad.ready && s.survey.ready) {
    auto &p = s.guide.previous;
    if (p.grounded && std::isfinite(p.gimbal) && std::abs(p.gimbal) <= .25) {
      Pose seed = s.pad.launch;
      seed.q = seed.q * tilt(p.gimbal);
      seed.p = seed.world(flip(p.offset));
      s.drift = 0;
      return s.survey.solve(frame, seed, s.triangulatedSigma);
    }
    if (guess.valid && s.guide.age < .4) {
      auto fit = s.survey.solve(frame, guess.camera, s.triangulatedSigma);
      if (fit.count()) {
        s.drift = 0;
        return fit;
      }
    }
  }
  if (s.guide.previous.grounded) {
    s.drift = 0;
    auto fix = s.pad.solve(s.spin, frame, s.guide.previous, error);
    s.spinError = error;
    return fix;
  }
  // Unlike local flow, retrieval must run even without a guide, and
  // when a stale packet predicts a different part of the map.
  if (s.trusted && (!s.last || s.recovering)) {
    auto match = s.place.find(s.chain, s.spin, frame, time);
    if (match.count() && (!s.last || !incompatible(s.last->pose, match.pose))) {
      s.control = s.place.surveyed;
      s.mapped = !s.control;
      if (s.control) {
        s.triangulatedSigma = s.place.inherited;
        s.spinError = error = s.place.uncertainty;
        s.drift = 0;
      } else {
        s.drift = std::max(s.place.inherited, std::sqrt(s.chain.commonVariance));
        s.local.landmarks = match.inliers;
        s.local.metric = match.count();
        for (auto &m : match.inliers)
          s.local.scale += m.scaleSigma * m.scaleSigma;
        s.local.scale = std::sqrt(s.local.scale / match.count());
      }
      // Do not apply the stale integrated prediction as a correction
      // to the map. Physical continuity is still checked on publication.
      if (!s.last) {
        input.valid = false;
        s.guide.valid = false;
        s.guide.calibration.active = false;
        s.guide.learned = {};
      }
      return match;
    }
    if (!s.place.ambiguous && !match.count()) {
      auto column = launchColumn(s, frame, time, error);
      if (column.count()) {
        s.guide.valid = false;
        s.guide.calibration.active = false;
        input.valid = false;
        return column;
      }
    }
  } else {
    s.columnTime = s.place.stamp = -1e10;
  }
  if (s.guide.previous.landing && guess.valid && (guess.camera.q * V{0, 0, 1}).y > .8) {
    auto fit = descent(s, frame, guess.camera, error);
    if (fit.count()) {
      s.drift = 0;
      s.spinError = error;
      return fit;
    }
  }
  // The downward spin can supply a loop on the way home, even
  // with no GPS hint. The plane is only a search warp. Registration
  // uses the original metric points and a second view confirms below.
  if (guess.valid && s.chain.commonVariance >= .01 && norm(guess.camera.p - s.pad.launch.p) < 5 &&
      (time - s.lastAnchor > .2 || (s.candidateTime < time && time - s.candidateTime <= .35))) {
    s.lastAnchor = time;
    auto fixed = returningView(s.spin, frame, guess.camera, error);
    if (fixed.count() >= 32 && fixed.cells >= 6 && fixed.rms <= 1.25 &&
        !incompatible(fixed.pose, guess.camera)) {
      s.drift = 0;
      s.spinError = error;
      return fixed;
    }
  }
  // Keep advancing the descriptor search even if correlated local
  // matches are plentiful. Search is sliced across several pictures.
  if (s.recovering && guess.valid && s.chain.connected) {
    auto global = localize(s, frame, time);
    if (global.count() >= 32 && global.cells >= 6 && !incompatible(global.pose, guess.camera)) {
      auto fixed = anchor(s, frame, global.pose, error);
      if (fixed.count() >= 32 && fixed.cells >= 6 && fixed.rms <= 1.25 &&
          !incompatible(fixed.pose, global.pose)) {
        s.drift = 0;
        s.spinError = error;
        return fixed;
      }
    }
  }
  auto pivot = guess.valid ? pivotSeed(s.spin, frame, s.guide) : std::nullopt;
  if (pivot) {
    auto fixed = anchor(s, frame, *pivot, error, 4);
    if (fixed.count() < 24 || fixed.cells < 5 || fixed.rms > 1.48)
      fixed = anchor(s, frame, *pivot, error, 8);
    if (fixed.count() >= 16 && fixed.cells >= 4 && !incompatible(fixed.pose, *pivot)) {
      auto fine = anchor(s, frame, fixed.pose, error);
      if (fine.count() >= 24 && fine.cells >= 5 && fine.rms <= 1.48)
        fixed = std::move(fine);
    }
    // Oblique floor patches undergo an anisotropic scale change at
    // steep pitch. Reproject their whole footprint on the local plane.
    if ((fixed.count() < 60 || fixed.rms > 1.15 || norm(fixed.pose.p - guess.camera.p) > .035) &&
        (pivot->q * V{0, 0, 1}).y > .3) {
      auto floor = returningView(s.spin, frame, *pivot, error);
      if (floor.cells >= 5 && floor.count() >= 24 && floor.rms <= 1.48 &&
          norm(floor.pose.p - guess.camera.p) < .07 &&
          norm((floor.pose.q.inverse() * pivot->q).v) < .04 &&
          (fixed.count() < 24 || fixed.cells < 5 || fixed.rms > 1.48 ||
           norm(fixed.pose.p - guess.camera.p) > .07 || floor.rms < fixed.rms))
        fixed = std::move(floor);
    }
    // Two near-horizontal keys can agree in yaw but have a long
    // along-ray lever arm. Also demand the oblique floor witnesses
    // when the pivot is taking these keys out of the field of view.
    if (s.pad.ready && s.pad.launch.p.y - pivot->p.y > 1.35 &&
        norm(pivot->p - s.pad.launch.p) < 5 && (pivot->q * V{0, 0, 1}).y < .35 &&
        (fixed.cells < 6 || fixed.rms > 1.15 || norm(fixed.pose.p - pivot->p) > .035)) {
      auto check = terrain(s, frame, *pivot, guess.camera, error);
      if (check.count()) {
        s.pivoted = true;
        return check;
      }
    }
    if (fixed.cells >= 5 && fixed.count() >= 24 && fixed.rms <= 1.48 &&
        norm(fixed.pose.p - guess.camera.p) < .07 &&
        norm((fixed.pose.q.inverse() * pivot->q).v) < .04) {
      s.pivoted = true;
      s.drift = 0;
      s.spinError = error;
      return fixed;
    }
  }
  if (guess.valid && !s.chain.recent.empty()) {
    if (s.pad.ready && s.pad.launch.p.y - guess.camera.p.y > 1.0 && s.last &&
        time - s.last->time <= .24 && s.chain.connected &&
        norm((s.last->pose.q.inverse() * guess.camera.q).v) > .003) {
      auto bearings = bearingTurn(*s.last, frame, guess.camera, flip(s.guide.previous.offset));
      s.chain.audit.rotation = bearings.count;
      if (bearings.count)
        guess.camera = bearings.seed;
    }
    s.local = extend(s.chain, frame, guess.camera, time,
                     s.guide.valid && !s.guide.speedRejected && time == s.guide.time &&
                         norm(s.guide.previous.velocity) < 2.3);
    if (s.pad.ready && s.pad.launch.p.y - guess.camera.p.y > 1.0 &&
        (guess.camera.q * V{0, 0, 1}).y > .04)
      angularSupport(s.local, s.chain, frame);
  }
  auto agrees = [&](Pose p) {
    return !guess.valid ||
           (norm(p.p - guess.camera.p) < 0.08 + std::min(0.48, s.guide.uncertainty() * 2) &&
            norm((guess.camera.q.inverse() * p.q).v) < 0.055 + std::min(0.08, s.guide.age * 0.002));
  };
  if (s.last && (!guess.valid || s.guide.age < 0.35 || !s.local.fit.support())) {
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
    auto fixed =
        radius ? anchor(s, frame, seed, error, radius) : returningView(s.spin, frame, seed, error);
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
      // A single narrow overlap through a doorway can shift a good
      // track along the optical axis. Reject a correction outside both
      // the calibrated motion and the local landmark constraints.
      // A glimpse of a distant wall during a pan can fit a displaced
      // camera even with many inliers. While the recent chain is live,
      // wait for local corroboration before accepting a large correction.
      if (s.chain.bridge(time) && !s.local.fit.support() && norm(offset) > .07)
        return {};
      if (s.local.metric >= 15 && s.local.fit.cells >= 5 && norm(offset) > .07 &&
          (norm(fixed.pose.p - s.local.fit.pose.p) > .06 + 2 * s.chain.sigma() ||
           (s.local.metric >= 40 && s.local.fit.bearings >= 80 &&
            norm(fixed.pose.p - s.local.fit.pose.p) > .07)))
        return {};
      // The final fixed resection has no motion prior. Only the
      // explicit correction below can move it toward a packet.
      s.influence = norm(offset) < 0.08 ? .18 : 0;
      fixed.pose.p = fixed.pose.p + offset * s.influence;
    }
    s.drift = 0;
    s.spinError = error;
    return fixed;
  };
  if (flow.count() || (guess.valid && (!s.local.fit.support() || time - s.lastAnchor > 0.29))) {
    s.lastAnchor = time;
    auto fixed =
        lock(flow.count() ? flow.pose : (s.local.fit.support() ? s.local.fit.pose : guess.camera),
             flow.count() ? 4 : 10);
    if (fixed.count()) {
      // A bearings-only predecessor has no metric tracks to retain.
      // Check the recovered control against all overlapping spin views
      // before accepting its support, even if two keys already solved it.
      if (guess.valid && s.retention < .25 && s.pad.launch.p.y - fixed.pose.p.y > 1.35 &&
          norm(fixed.pose.p - s.pad.launch.p) < 6 && norm(fixed.pose.p - guess.camera.p) < .07) {
        auto confirmed = terrain(s, frame, fixed.pose, guess.camera, error);
        if (confirmed.count())
          return confirmed;
      }
      return fixed;
    }
  }
  if (guess.valid && s.chain.connected) {
    // The lift can have plentiful short-baseline points while
    // accumulating a common scale error. Recheck the launch column
    // before that happens, even with a healthy local point count.
    bool climb =
        s.pad.ready && s.chain.sinceSpin > .18 &&
        std::hypot(guess.camera.p.x - s.pad.launch.p.x, guess.camera.p.z - s.pad.launch.p.z) < .6;
    if ((s.local.metric < 35 || climb) && s.pad.launch.p.y - guess.camera.p.y > 1.35 &&
        norm(s.pad.launch.p - guess.camera.p) < 6) {
      auto fixed = terrain(s, frame, guess.camera, guess.camera, error);
      if (fixed.count())
        return fixed;
    }
    // The coarse pose can supply a search centre, never a correspondence.
    // Keep all the regular PnP, spread and motion-consistency gates.
    if (s.guide.previous.hasHint && s.guide.age > 1 && !s.last) {
      Pose seed(s.guide.previous.hint);
      // A level camera can still see the floor in its lower rows.
      // Test incidence on the actual landmark rays in returningView.
      if (agrees(seed)) {
        auto fixed = lock(seed, 0);
        if (fixed.count())
          return fixed;
      }
    }
    // On a tight turn the delayed yaw can miss even the wider patch
    // search. A descriptor resection to the nearest known spin key
    // can close the loop from outside the optical flow capture radius.
    if (s.guide.age > .6) {
      const Reference *near = nullptr;
      double best = .62;
      for (auto &ref : s.spin) {
        double score = norm(ref.pose.p - guess.camera.p) +
                       2.5 * norm((ref.pose.q.inverse() * guess.camera.q).v);
        if (score < best) {
          best = score;
          near = &ref;
        }
      }
      if (near) {
        auto m = associate(*near, frame.corners());
        auto match = consensus(frame.k, m, near->pose, true);
        if (match.count() >= 24 && match.count() * 2 >= int(m.size()) && match.cells >= 6 &&
            agrees(match.pose) && !incompatible(match.pose, guess.camera)) {
          auto fixed = lock(match.pose, 4);
          if (fixed.count())
            return fixed;
        }
      }
    }
    // After a gap the nearby key needs the same global ambiguity
    // and two-view checks as a distant place.
    auto loop = s.last || s.chain.bridge(time) ? s.chain.revisit(frame, guess.camera, time) : Fit{};
    if (loop.count() && loop.surveyed >= 0) {
      s.control = true;
      s.triangulatedSigma = loop.surveyed;
      loop.surveyed = -1; // no precision bonus from reusing a key
      s.drift = 0;
      s.retention = 1;
      return loop;
    }
    if (loop.count()) {
      // Do not recalibrate heading on relative keys.
      s.guide.centre.p = guess.camera.p + (loop.pose.p - guess.camera.p) * 0.65;
      s.mapped = true;
      s.drift = s.chain.sigma();
      return loop;
    }
    if (s.local.metric >= 15 && s.local.fit.support() >= 22 && s.local.fit.cells >= 5) {
      s.mapped = true;
      s.drift = s.chain.sigma();
      s.retention = std::max(s.retention, s.local.portion);
      return s.local.fit;
    }
  }
  if (!(s.recovering && guess.valid && s.chain.connected) && !flow.count() &&
      (s.search || !guess.valid || (s.last && !s.last->points.empty()) ||
       time - s.lastSearch > 0.45)) {
    s.lastSearch = time;
    auto global = localize(s, frame, time);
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
      if (!guess.valid) {
        s.drift = 0;
        return global;
      }
    }
  }
  error = std::max(error, s.spinError);
  if (!guess.valid) {
    s.drift += 0.009;
    return flow;
  }
  s.drift = s.guide.uncertainty();
  if (flow.count() && norm(flow.pose.p - guess.camera.p) < 0.055) {
    s.mapped = true;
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
  if (s->creditTime >= 0)
    s->depthCredit = std::clamp(s->depthCredit + 3 * (time - s->creditTime), 0., 6.);
  s->creditTime = time;
  s->chain.audit = {};
  s->usablePicture = false;
  s->geometry = s->qualityPenalty = 0;
  s->precise = false;
  Image frame(l, y);
  if (s->last && (time - s->last->time > 0.4 || time - s->last->time < 0.001))
    loseTracks(s);
  auto travel = s->guide.travel;
  auto armOffset = flip(prior.offset);
  auto oldCentre = s->guide.centre.p - s->guide.centre.q * armOffset;
  // A missing sample says nothing about the next one. Keep the last
  // actual encoder endpoint through a gap, without refreshing its age.
  auto priorGuide = s->guide;
  auto guess = s->guide.advance(prior, time);
  bool hasMotion =
      std::isfinite(prior.yaw) && std::isfinite(prior.gimbal) && norm(prior.velocity) < 2.3;
  if (!hasMotion && priorGuide.valid && time - priorGuide.time < .25) {
    s->guide = priorGuide;
    s->guide.previous.grounded = prior.grounded;
    s->guide.previous.landing = prior.landing;
    s->guide.calibration.active = false;
    s->guide.steady = false;
  }
  if (!guess.valid && hasMotion && priorGuide.valid && !prior.grounded) {
    double dt = time - priorGuide.time;
    if (dt > 0 && dt <= .45 && std::isfinite(priorGuide.previous.yaw) &&
        std::isfinite(priorGuide.previous.gimbal) && norm(priorGuide.previous.velocity) < 2.3) {
      // This is a search hint only. Reacquisition still needs PnP.
      auto start = priorGuide.previous;
      Pose candidate = priorGuide.centre;
      double d = std::remainder(prior.yaw - start.yaw, 2 * std::acos(-1.));
      Rotation q = candidate.q * tilt(-start.gimbal);
      auto end = Rotation{{0, std::sin(d / 2), 0}, std::cos(d / 2)} * q;
      auto next = end * tilt(prior.gimbal);
      candidate.p = candidate.p +
                    (q * flip(start.velocity) + end * flip(prior.velocity)) * (.5 * dt) +
                    (next * armOffset - candidate.q * armOffset);
      candidate.q = next;
      guess = {candidate, true};
      s->guide.centre = candidate;
      s->guide.valid = true;
    }
  }
  // A good global match outside the old budget may propose search
  // centres on the next picture only. It must still match independently.
  if (!s->last && !guess.valid && time - s->proposedTime <= .24 && s->trusted &&
      norm(s->proposal.p - s->trusted->p) < 1.5) {
    guess = {s->proposal, true};
    if (hasMotion) {
      auto body = guess.camera.q * tilt(-prior.gimbal);
      guess.camera.p = guess.camera.p + body * flip(prior.velocity) * (time - s->proposedTime);
    }
  }
  if (s->last && time - s->last->time <= .24 && !prior.grounded && s->chain.connected) {
    const Pose &prev = s->last->pose;
    const double dt = time - s->last->time;
    Pose optical = prev;
    if (s->interval > 0)
      optical.q = prev.q * Rotation{s->turn.v * std::min(1.5, dt / s->interval), s->turn.w};
    V body = prev.p - prev.q * armOffset + s->velocity * dt;
    if (guess.valid && !s->guide.speedRejected) {
      V prediction = guess.camera.p - guess.camera.q * armOffset;
      if (norm(prediction - body) < .06)
        body = body + (prediction - body) * .70;
      if (norm((optical.q.inverse() * guess.camera.q).v) < .09)
        optical.q = guess.camera.q;
    }
    optical.p = body + optical.q * armOffset;
    guess = {optical, true};
  }
  // Packet predictions are patch centres only. A discontinuity must
  // not veto independent image geometry or set the translation scale.
  if (s->guide.speedRejected && !s->last)
    guess.valid = false;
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
    s->place.stamp = s->columnTime = -1e10;
    s->search.reset();
    return {};
  }
  s->previous = frame.pixels;
  s->usablePicture = true;
  double error = 0;
  auto fit = update(*s, frame, time, error, guess);
  // Reject a remote repeated-wall solution whose relative heading
  // contradicts the most recent verified spin observation. Never use
  // an absolute compass angle as the spin yaw.
  if (!s->last && fit.support() && time - s->yawTime < 30 && std::isfinite(prior.gimbal) &&
      std::isfinite(prior.yaw)) {
    auto f = fit.pose.q * tilt(-prior.gimbal) * V{0, 0, 1};
    double delta =
        std::remainder(std::atan2(f.x, f.z) - prior.yaw - s->yawZero, 2 * std::acos(-1.));
    if (std::abs(delta) > .22 + .006 * (time - s->yawTime))
      fit = {};
  }
  // A global resection after loss can lie outside the old search
  // budget. Hold it privately until a second strong exposure agrees.
  // Check physical continuity again at publication in Tracker.swift.
  bool distant = !s->last && s->trusted && norm(fit.pose.p - s->trusted->p) > .15;
  bool lost = !s->last && s->trusted && !s->chain.bridge(time);
  if (!s->control && !s->mapped && !prior.grounded && fit.support() &&
      (lost || distant || (s->chain.commonVariance >= .01 && s->drift == 0))) {
    V correction = fit.pose.p - guess.camera.p;
    bool predicted = guess.valid && !incompatible(fit.pose, guess.camera);
    double dt = time - s->proposedTime;
    bool continuous = dt > 0 && dt <= .35 && norm(fit.pose.p - s->proposal.p) < .045 + dt * 1.5 &&
                      norm((fit.pose.q.inverse() * s->proposal.q).v) < .025 + dt;
    bool repeated = predicted && time - s->candidateTime <= .35 &&
                    norm(correction - s->candidateCorrection) < .035;
    if (fit.cells < 6 || fit.count() < 32 || fit.rms > 1.25) {
      fit = {};
      s->candidateTime = s->proposedTime = -1e10;
    } else {
      s->candidateTime = predicted ? time : -1e10;
      s->candidateCorrection = correction;
      s->proposedTime = time;
      s->proposal = fit.pose;
      if (lost && !distant && s->drift == 0 && !s->ephemeral &&
          sameControl(frame, fit, *s->trusted))
        continuous = true;
      if ((lost || !predicted) && !continuous) {
        fit = {};
      } else if (!repeated && !continuous && s->chain.commonVariance >= .01) {
        s->mapped = true;
        s->drift = std::sqrt(s->chain.commonVariance);
      }
    }
  }
  if (s->chain.connected) {
    V change{};
    if (s->last && fit.support()) {
      auto &prev = s->last->pose;
      change = fit.pose.p - prev.p - (fit.pose.q * armOffset - prev.q * armOffset);
    } else if (guess.valid && s->chain.bridge(time))
      // Charge a short prediction gap. Once disconnected there is
      // no odometry. A future place match inherits the entire floor
      // at disconnect, never an integral of stale speed packets.
      change = guess.camera.p - guess.camera.q * armOffset - oldCentre;
    // Visual scale uncertainty is not calibrated away by agreeing
    // velocity packets. A reversal cannot erase a correlated bias.
    if (s->mapped && s->local.metric >= 15)
      s->chain.scaleNoise = std::max(.03, s->local.scale);
    s->chain.step(change, 0);
    if (s->mapped || s->drift > 0)
      s->drift = std::max(s->drift, s->chain.sigma());
  }
  if (guess.valid)
    s->pair = Observation{frame, guess.camera, {}, time};
  else
    s->pair.reset();
  if (!fit.support()) {
    if (guess.valid && s->chain.connected && s->chain.bridge(time) && !s->chain.recent.empty()) {
      if (s->local.partial)
        s->chain.lastVisual = time;
      s->chain.unsupported += .03 * (s->guide.travel - travel);
      s->chain.append({frame, guess.camera, {}, time}, {});
    }
    loseTracks(s);
    return {};
  }
  if (!s->recovering || !s->mapped)
    s->search.reset();
  if (!s->ephemeral && fit.count() >= 12 && !s->mapped)
    s->window.adjust(frame, fit);
  // Gimbal is a rotation about body right, never the drone's own yaw.
  // Accept only if undoing it leaves a plausible upright airframe.
  Pose body = fit.pose;
  V arm = fit.pose.q * flip(prior.offset);
  // The lagged sample can be a full picture behind on a fast tilt.
  // Compare to the latest encoder sample instead, after independent
  // metric resection. Keep the same upright and pitch checks.
  if (s->pivoted)
    prior.gimbal = s->guide.raw.gimbal;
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
    // Pressure height is a gate on drift outside its 14 cm sensor envelope.
    double altitude = -prior.altitude - (fit.pose.p.y - arm.y);
    if (s->mapped && std::isfinite(altitude))
      s->drift = std::max(s->drift, std::max(0., std::abs(altitude) - .14) / 3);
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
  // On a close floor, broad flat planks dominate a whole-image
  // gradient average even when the registered corners are sharp.
  // Check *live* two-axis step edges at distinct inlier sites. Preserve
  // the full frame blur veto unless metric PnP is well constrained.
  if (detail < 1 && pitchValid && !s->mapped && !s->ephemeral && s->drift == 0 && fit.cells >= 8 &&
      fit.count() >= 60 && fit.rms <= 1.48 && (fit.pose.q * V{0, 0, 1}).y > .90) {
    bool seen[24 * 14] = {};
    int sharp = 0;
    unsigned regions = 0;
    for (const auto &m : fit.inliers) {
      auto p = m.pixel;
      auto z = fit.pose.local(m.point).z;
      if (!(z > .2 && z < 1.6 && frame.k.inside(p, 6)))
        continue;
      int x = int(p.x), y = int(p.y);
      int site = 24 * (14 * y / frame.k.h) + 24 * x / w;
      if (seen[site])
        continue;
      int dx = 0, dy = 0;
      for (int j = -4; j <= 4; ++j) {
        auto v = frame.pixels.data() + (y + j) * w + x;
        for (int i = -4; i <= 4; ++i) {
          dx = std::max(dx, std::abs(v[i] - v[i + 1]));
          dy = std::max(dy, std::abs(v[i] - v[i + w]));
        }
      }
      if (std::min(dx, dy) < 12)
        continue;
      seen[site] = true;
      sharp++;
      regions |= 1u << (4 * (3 * y / frame.k.h) + 4 * x / w);
    }
    if (__builtin_popcount(regions) >= 6 && sharp >= 32)
      detail = std::max(detail, std::min(1., sharp / 50.));
  }
  double quality = detail * (0.55 + 0.45 * s->retention) / (1 + 0.16 * fit.rms * fit.rms);
  const double spinSigma = error;
  // Range uncertainty projects into position in metres. Limit the
  // effective sample count because adjacent rays share depth bias.
  double range = 0;
  for (const auto &m : fit.inliers)
    range += fit.pose.local(m.point).z;
  range /= std::max(1, fit.count());
  double geometry =
      range * (spinSigma + fit.rms / frame.k.fx) / std::sqrt(std::max(1., fit.cells / 2.));
  // A small reprojection RMS can hide a large translation when
  // orientation and translation are correlated, e.g. through a doorway.
  // Keep the disagreement with the short motion prediction until
  // several observations agree, even if registration reset the drift.
  if (guess.valid && s->drift == 0) {
    double innovation = norm(fit.pose.p - guess.camera.p);
    s->disagreement = std::max(0.8 * s->disagreement, std::min(0.15, innovation));
  } else if (!guess.valid)
    s->disagreement = 0;
  s->geometry = geometry;
  s->qualityPenalty = 0.025 * (1 - quality);
  error = 0.008 + geometry + s->drift + s->qualityPenalty;
  if (s->mapped) {
    double local = 0.02 + 0.012 * fit.rms + 0.015 * (1 - quality);
    error = std::hypot(local, s->drift);
  }
  if (guess.valid) {
    double lever = std::max(0., range - 2.) * fit.rms / frame.k.fx;
    error = std::hypot(error, s->disagreement) + lever;
  }
  // The measured pad discrepancy and the phone pose bound are
  // common to all points on a wall. Neither averages down with cells.
  error = std::hypot(error, s->triangulatedSigma);
  if (prior.grounded) {
    double discrepancy = norm(fit.pose.p - arm - s->pad.launch.p);
    error = std::hypot(error, std::hypot(discrepancy, s->pad.bound) / 3);
  }
  // Confidence describes support. Precision belongs to the radial
  // bound. Keep the former accuracy gate for absolute reset and
  // clearance evidence, never for continuing the local landmark chain.
  double confidence = std::min({0.96, fit.support() / 50., fit.cells / 8.});
  confidence *= quality;
  if (s->ephemeral)
    confidence = std::min(confidence, 0.35);
  // Preserve the original recognition and confidence gates. Charge the
  // whole motion innovation and a full pixel of angular uncertainty
  // even when the two independent resections agree. Only an uninterrupted
  // run of confirmed phone observations qualifies.
  if (confidence > .5 && guess.valid && !s->ephemeral && !s->mapped && s->drift == 0 &&
      fit.surveyed >= 0 && s->disagreement < .025 && quality > .62 && !prior.grounded && s->last &&
      time - s->last->time <= .2) {
    s->consecutive = std::min(3, s->consecutive + 1);
    if (s->consecutive == 3) {
      double angular = range * std::max(1., fit.rms) / frame.k.fx;
      double direct = std::hypot(.008, std::hypot(fit.surveyed, angular));
      direct = std::hypot(direct, std::hypot(s->qualityPenalty, s->disagreement));
      // The phone pose and scale can require a larger bound too.
      error = direct;
      // The endpoint check uses the two independent resections and
      // pixel uncertainty. Shared range scale is charged on the chord
      // instead of pretending it is two unrelated position errors.
      s->differential = std::hypot(fit.separation, angular);
      s->precise = true;
    }
  } else
    s->consecutive = 0;
  if (!s->mapped && s->drift == 0 && error >= .10) {
    // A loose absolute hypothesis may constrain relative motion, but
    // cannot initialize a registration or retire a shared error term.
    if (s->chain.connected)
      s->mapped = true;
    else
      confidence = 0;
  }
  if (!s->mapped && s->drift == 0 && confidence > .5) {
    s->chain.close(guess.valid ? guess.camera : fit.pose, fit.pose, s->chain.root, 0);
    Pose measurement = fit.pose;
    if (s->pivoted && pitchValid) {
      // Keep the integrated attitude on the encoder timeline. Otherwise
      // the next prediction adds the already observed tilt a second time.
      measurement.q = body.q * tilt(s->guide.previous.gimbal);
      measurement.p = fit.pose.p - arm + measurement.q * armOffset;
    }
    s->guide.observe(measurement);
    if (s->pair)
      s->pair->pose = s->guide.centre;
  }
  body.p = fit.pose.p - arm;
  if (!pitchValid && (body.q * V{0, 1, 0}).y < 0.86)
    confidence = 0;
  int count = fit.support();
  if (s->mapped && confidence > .5 && hasMotion) {
    s->guide.valid = true;
    s->guide.centre = fit.pose;
  }
  if (s->ephemeral)
    fit.inliers.clear();
  s->last = Observation{std::move(frame), fit.pose, std::move(fit.inliers), time};
  // Different landmarks enter each fit. Differential uncertainty
  // follows their range and the number of independent image regions,
  // not the number of depth pixels the map will contain.
  const double regions = std::sqrt(std::max(1., fit.cells / 2.));
  s->last->angular = fit.rms / regions;
  s->last->endpoint = range * std::hypot(spinSigma, fit.rms / s->last->image.k.fx) / regions;
  auto &landmarks = s->local.landmarks;
  if (s->mapped) {
    // The local fit and the independent bearing fit can differ.
    // Keep only landmarks consistent with the chosen camera.
    auto &view = *s->last;
    landmarks.erase(std::remove_if(landmarks.begin(), landmarks.end(),
                                   [&](const Match &m) {
                                     V q = view.pose.local(m.point);
                                     return q.z < .2 ||
                                            view.image.k.project(q).squared(m.pixel) > 9;
                                   }),
                    landmarks.end());
  }
  // A verified pair keeps the recent image sequence contiguous. Reserve
  // map insertion for metric fits. Losing this image would turn a single
  // weak frame during a turn into a permanent break in the chain.
  if (s->chain.bridge(time) || s->mapped || s->drift == 0) {
    s->chain.lastVisual = time;
    if (!s->ephemeral && (s->mapped || s->drift == 0))
      s->chain.append(*s->last, s->mapped ? landmarks : s->last->points, error, confidence > .5);
    else
      s->chain.append(*s->last, {});
  }
  double relative = 0;
  if (confidence > 0.5 && error < .10) {
    relative = s->window.measure(*s->last, depth, width, height, spinSigma);
    s->window.append(*s->last);
    // Keep pose refinement and keyframe selection independent of the
    // downstream 3 Hz publication budget.
    if (relative > 0) {
      if (s->depthCredit >= 1) {
        s->depthCredit -= 1;
      } else {
        relative = 0;
        s->window.reason = Window::cadence;
      }
    }
  }
  return {fit.pose.ar(),
          error,
          confidence,
          count,
          relative,
          body.ar(),
          flip(s->velocity),
          s->interval > 0 && norm(s->velocity) < 3,
          relative > 0 ? sites(s->last->image).size() / (24. * 14) : 0,
          s->mapped || s->drift > 0 || s->ephemeral ? 1.
          : s->pivoted || prior.grounded            ? 0.
                                                    : s->influence};
}

// A hover bridge is strictly an output. Even if a weak visual fit
// survived, its pixels and points must not become a new baseline.
void dt_recover(DTState *s, int needed) { s->recovering = needed != 0; }

void dt_drop_bridge(DTState *s, double time) {
  auto &chain = s->chain;
  if (!chain.recent.empty() && chain.recent.back().time == time)
    chain.recent.pop_back();
  if (!chain.map.empty() && chain.map.back().view.time == time)
    chain.map.pop_back();
  if (chain.lastVisual == time)
    chain.lastVisual = chain.recent.empty() ? -1e10 : chain.recent.back().time;
  s->pair.reset();
  s->search.reset();
  s->local = {};
  loseTracks(s);
}

double dt_floor(DTState *s, double exposureSigma) {
  if (!s->last)
    return 0;
  if (!s->mapped && s->drift == 0 && !s->ephemeral) {
    if (exposureSigma < .10)
      return 0;
    // The packet clock and lever-arm velocity can consume the rest
    // of the precision budget after RANSAC. Such a picture must not
    // certify a return or serve as a stereo baseline on the next call.
    s->mapped = true;
    s->precise = false;
    s->consecutive = 0;
    s->window = {};
  }
  double sigma = std::sqrt(s->chain.commonVariance);
  for (auto &m : s->last->points)
    sigma = std::max(sigma, m.poseSigma);
  for (auto &m : s->local.landmarks)
    sigma = std::max(sigma, m.poseSigma);
  return sigma;
}
void dt_commit(DTState *s, double time, double sigma, int trusted) {
  auto &c = s->chain;
  if (!trusted) {
    // Keep a picture pair for motion search but no metric features
    // from a failed capture.
    if (!c.recent.empty() && c.recent.back().time == time)
      c.recent.back().points.clear();
    s->consecutive = 0;
    if (!c.map.empty() && c.map.back().view.time == time)
      c.map.pop_back();
    return;
  }
  bool fixed = sigma < .1 && s->last && s->drift == 0 && !s->mapped && !s->ephemeral;
  if (s->last)
    s->trusted = s->last->pose;
  if (fixed && std::isfinite(s->guide.raw.gimbal) && std::isfinite(s->guide.raw.yaw)) {
    auto f = s->last->pose.q * tilt(-s->guide.raw.gimbal) * V{0, 0, 1};
    s->yawZero = std::atan2(f.x, f.z) - s->guide.raw.yaw;
    s->yawTime = time;
  }
  c.commit(time, sigma, fixed);
  // Extend the rolling window onto previously unseen walls even while
  // the phone is still in view. Never add stereo points to the archived
  // control. Check the final absolute fit before accepting each ray.
  if (fixed && !c.recent.empty() && c.recent.back().time == time && s->local.metric >= 15 &&
      norm(s->local.fit.pose.p - s->last->pose.p) < .025) {
    auto &v = c.recent.back();
    for (auto m : s->local.landmarks) {
      if (m.scaleSigma == 0)
        continue;
      if (v.points.size() >= 260)
        break;
      auto q = v.pose.local(m.point);
      if (q.z < .2 || v.image.k.project(q).squared(m.pixel) > 2.25)
        continue;
      m.poseSigma = std::max(m.poseSigma, sigma);
      v.points.push_back(m);
    }
  }
  if (!c.recent.empty() && c.recent.back().time == time) {
    auto &v = c.recent.back();
    auto &keys = c.map;
    auto direction = v.pose.q * V{0, 0, 1};
    if (direction.y > .04 && v.points.size() < 175 && s->pad.launch.p.y - v.pose.p.y > 1.0)
      c.audit.ground = carryGround(s->spin, v, sigma);
    // Close to a surveyed view keep the active short-range tracks
    // unchanged. Replacing them prematurely with re-triangulated
    // depths can displace the stereo window even on a static desk.
    // Prepare long chords in the archive for a later return.
    bool inside = std::any_of(s->spin.begin(), s->spin.end(), [&](const Reference &r) {
      return norm(v.pose.p - r.pose.p) < 1.4 && norm((v.pose.q.inverse() * r.pose.q).v) < .35;
    });
    bool keyframe = !keys.empty() && keys.back().view.time == time;
    if (inside && !keyframe)
      return;
    Matches original;
    if (inside)
      original = v.points;
    c.audit.frontier = seedFrontier(c, v);
    c.audit.revised = bundle(v, keys);
    // Commit after stereo insertion, including on views with spin
    // support. The independent control archive above stays immutable.
    if (keyframe) {
      keys.back().view.points = v.points;
      for (const auto &m : v.points)
        keys.back().variance = std::max(keys.back().variance, m.poseSigma * m.poseSigma);
    }
    if (inside)
      v.points = std::move(original);
  }
}
double dt_projected_bound(const DTState *s, double base, double distance) {
  return 3 * std::sqrt(std::max(base * base / 9, s->chain.commonVariance) +
                       s->chain.growth(distance, 0));
}

double dt_endpoint(const DTState *s) { return s->precise ? s->differential : INFINITY; }

DTAudit dt_audit(const DTState *s) {
  const auto &c = s->chain;
  auto d = c.audit;
  if (!s->usablePicture)
    return d;
  auto &l = s->local.audit;
  d.baseline = l.baseline;
  d.tried = l.tried;
  d.paired = l.paired;
  d.failed = l.failed;
  d.parallax = l.parallax;
  d.disagree = l.disagree;
  d.made = l.made;
  d.surviving = l.surviving;
  d.inherited = 3 * std::sqrt(c.commonVariance);
  d.recent = int(c.recent.size());
  d.controls = int(c.controls.size());
  if (!c.recent.empty() && c.recent.back().time == s->creditTime) {
    for (const auto &m : c.recent.back().points)
      d.kept += m.birth == s->creditTime;
    d.archived = !c.map.empty() && c.map.back().view.time == s->creditTime;
  }
  return d;
}

DTMapStats dt_stats(const DTState *s) {
  const auto &c = s->chain;
  const auto &b = s->window.budget;
  return {int(c.map.size()),
          int(s->local.landmarks.size()),
          c.loops,
          s->local.fit.bearings,
          s->local.metric,
          int(s->last && s->drift == 0 && !s->mapped),
          c.sinceSpin,
          std::max(c.sigma(), std::sqrt(c.commonVariance)),
          s->guide.scale,
          s->guide.zero,
          s->window.reason,
          s->geometry,
          s->qualityPenalty,
          s->disagreement,
          int(s->precise),
          s->local.fit.cells,
          s->local.fit.rms,
          b.common,
          b.motion,
          b.stereo,
          b.edge,
          b.footprint};
}

DTField dt_field(DTState *s, DTLens l, const uint8_t *y, double time, DTPose pose,
                 double scaleNoise, double speedNoise, double yawNoise, float *depth, int width,
                 int height) {
  if (!s->usablePicture) {
    s->field = {};
    return {-1, 0, 0, 0, 0, 0};
  }
  return s->field.measure({Image(l, y), Pose(pose), {}, time}, scaleNoise, speedNoise, yawNoise,
                          depth, width, height);
}

// A forecast is conditional on visibility. It cannot anticipate occlusion,
// blur, people or lighting. Deduplicate rays on the proposed image before
// predicting spread. Query cost is independent of total flight duration.
int dt_forecast(const DTState *s, DTPose candidate, DTLens lens, DTLandmark *out, int capacity,
                int *regions, int *anchors) {
  Pose pose(candidate);
  Camera k(lens);
  int count = 0;
  unsigned mask = 0;
  std::array<bool, 32 * 18> used{};
  auto project = [&](const auto &source, const auto &points, double sigma, bool fixed) {
    if (!std::isfinite(sigma) || sigma > .1)
      return;
    auto &ref = source.pose;
    const size_t n = std::min<size_t>(points.size(), 180);
    for (size_t i = 0; i < n && count < capacity; i++) {
      const auto &m = points[i * points.size() / n];
      V v = pose.local(m.point);
      if (v.z < .2)
        continue;
      auto p = k.project(v);
      if (!k.inside(p, 16))
        continue;
      V a = m.point - ref.p, b = m.point - pose.p;
      double distance = norm(a), current = norm(b);
      // Require similar view incidence and stay inside the patch
      // sampler's scale range, with headroom for foreshortening.
      double alignment = dot(a, b) / (distance * current);
      double scale = current / distance;
      if (!(alignment > .92 && scale >= .65 && scale <= 1.5 &&
            norm((ref.q.inverse() * pose.q).v) < .45))
        continue;
      auto &occupied = used[int(32 * p.x / k.w) + 32 * int(18 * p.y / k.h)];
      if (occupied)
        continue;
      double contrast = Patch(source.image, m.pixel).energy;
      if (contrast < 1600)
        continue;
      double quality = std::min(1., contrast / 8000) * alignment * std::min(scale, 1 / scale) /
                       (1 + sigma / .05);
      if (quality < .2)
        continue;
      occupied = true;
      mask |= 1u << (int(4 * p.x / k.w) + 4 * int(3 * p.y / k.h));
      out[count++] = {flip(m.point), flip(ref.p), .65 * distance, 1.5 * distance,
                      quality,       sigma,       int(fixed)};
    }
  };
  for (auto &r : s->spin) {
    if (count >= capacity)
      break;
    project(r, r.points, r.bound / 3, true);
  }
  *anchors = __builtin_popcount(mask);
  for (auto it = s->chain.map.rbegin(); it != s->chain.map.rend() && count < capacity; ++it)
    project(it->view, it->view.points, std::sqrt(it->variance), false);
  *regions = __builtin_popcount(mask);
  return count;
}
