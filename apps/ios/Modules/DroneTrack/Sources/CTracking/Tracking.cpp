#include "Background.hpp"
#include "Chain.hpp"
#include "Field.hpp"
#include "InputCheck.hpp"
#include "Pad.hpp"
#include "Pivot.hpp"
#include "Proof.hpp"
#include "Refind.hpp"
#include "Search.hpp"
#include "Still.hpp"
#include "Turn.hpp"
#include "Survey.hpp"
using namespace vision;

struct DTState {
  std::vector<Reference> spin;
  place::Background background;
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
  Chain chain;
  std::optional<Registration> search;
  Refind refind;
  Local local;
  bool retry = false;
  bool mapped = false, pivoted = false;
  double lastAnchor = -1e10;
  bool ephemeral = false;
  double disagreement = 0, triangulatedSigma = 0;
  double lastSearch = -1e10;
  std::optional<Observation> pair;
  double interval = 0, drift = 0, retention = 1, spinError = 0;
  // Displacement of the camera between the last two consecutive pictures
  // that were both placed without speed readings, per second.
  std::optional<V> glide;
  bool fixed = false;
  double lag = 0;
  Stillness still;
  // The fix was found without the speed readings' prediction.
  bool proved = false;
  Proof proof;
  Turn attitude;
  // The position has evidence besides a search of the phone scan: the launch
  // spot, and pictures or short, bounded motion ever since.
  bool rooted = false;
};

DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
static void loseTracks(DTState *s) {
  s->last.reset();
  s->window = {};
  s->velocity = s->cameraVelocity = {};
  s->glide.reset();
  s->fixed = false;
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
  s->background.reset();
  s->refind.expire();
  s->guide = {};
  s->field = {};
  s->retry = false;
  s->chain = {};
  s->search.reset();
  s->pair.reset();
  s->disagreement = 0;
  s->proof.reset();
  s->rooted = false;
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
  s->background.add(frame, pose, Camera(dl), depth);
  s->attitude.add(points, pose.p, uncertainty, bound);
  s->spin.push_back({pose, std::move(points), uncertainty, std::move(frame), bound});
  return 1;
}

int dt_finish_scan(DTState *s) {
  if (place::inconsistentScale(s->spin))
    return 0;
  s->background.prepare();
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

Fit anchor(const DTState &, const Image &, Pose, double &, int);

Fit localize(DTState &s, const Image &frame, double time) {
  // Start the whole-map check on the first level exposure. While its
  // descriptors are being checked, independently resect each fresh
  // image against phone landmarks. These votes alone never publish.
  auto &memory = s.refind;
  bool level = !s.guide.valid && !s.last && memory.levelled(s.guide.raw) &&
               (memory.needed(time) || time - memory.trusted > .25);
  if (level && !memory.returning) {
    memory.pending.reset();
    // Finish a level query already in progress at its original cadence.
    // A later picture might not show the only distinguishing feature.
    if (s.search && s.search->time - memory.trusted <= .25 && memory.levelled(s.search->prior))
      level = false;
    else
      s.search.reset();
  }
  memory.returning = level;
  if (!s.search)
    s.search.emplace(frame, level ? s.guide.raw : s.guide.previous, time);
  // Leave headroom for local matching during recovery.
  int budget = 16;
  if (s.spin.size() > 8) {
    if (s.guide.valid)
      budget = 8;
    else if (!std::isfinite(s.guide.previous.yaw))
      budget = 12; // Leave room for visual rotation and dense verification.
  }
  // In a sustained dropout the flow and map solvers are idle. Spend their slice on recognition.
  if (level || (!s.guide.valid && !s.last && s.refind.needed(time) && s.refind.level &&
                !memory.levelled(s.guide.raw)))
    budget = std::clamp(int(s.spin.size()) - 1, 1, 32);
  // After an unsuccessful sweep keep a second exposure from the
  // direct pass. Run its full check alongside the next sweep, without
  // changing which exposures the normal search sees or prefers.
  auto &retry = s.refind.spare;
  bool done = false;
  if (!s.guide.valid && !s.last && s.refind.needed(time) && !s.refind.level) {
    auto cursor = s.search->cursor;
    if (!retry && s.refind.missed && cursor * 2 >= s.spin.size() && cursor < s.spin.size())
      retry.emplace(frame, s.guide.previous, time);
    if (retry && retry->time < s.search->time)
      done = retry->advance(s.spin, budget);
  } else
    retry.reset();
  if (!level && s.search->cursor == 0 && !s.retry && !s.chain.connected &&
      std::isfinite(s.guide.previous.yaw) && s.spin.size() > 8)
    s.search->paired = budget / 2;
  if (!s.search->advance(s.spin, budget)) {
    if (level) {
      double noise = 0;
      auto fixed = anchor(s, frame, memory.seed(s.guide.raw), noise, 10);
      memory.verify(frame, fixed, time);
    } else if (retry && retry->cursor >= s.spin.size() && retry->winner >= 0 &&
               retry->support >= 32 && time - retry->time <= 1.2) {
      // The spare exposure has searched every direct key. Test its
      // hypothesis against live phone landmarks while finishing the
      // reflection veto. Nothing can publish before both sweeps end.
      double noise = 0;
      auto pose = retry->fits[retry->winner].pose;
      memory.verify(frame, anchor(s, frame, pose, noise, 10), time);
    }
    // While acquiring with heading, prefer a new exposure to spending
    // several more frames on a strong but ambiguous provisional match.
    // Always complete the next sweep so an early mirror cannot starve
    // a stronger correct view later in a large spin.
    if (s.search->paired && s.search->blocked()) {
      s.background.veto = true;
      s.search.reset();
      s.retry = true;
    }
    return {};
  }
  s.retry = false;
  int extra = level && memory.agreements >= 2 && memory.recent(time) &&
                      2 * s.search->reflected >= s.search->support
                  ? s.refind.controlSupport(*s.search, s.guide.raw, time)
                  : 0;
  auto fit = s.search->finish(s.spin, frame, level ? s.guide.raw : s.guide.previous, time, extra);
  // Never retry a rejected winner or a reflected match by seeding locally.
  s.background.veto =
      s.search->live.size() < 20 || s.search->winner >= 0 || s.search->reflected >= 7;
  if (extra && fit.count() && incompatible(fit.pose, s.refind.level->pose))
    fit = {};
  if (level && (!extra || !fit.count()))
    memory.pending.reset();
  memory.assisted = extra && fit.count();
  if (done) {
    if (!fit.count() && time - retry->time <= 1.2)
      fit = retry->finish(s.spin, frame, s.guide.previous, time);
    retry.reset();
  }
  if (!memory.assisted && fit.count() && s.refind.needed(time))
    memory.certify(fit.pose, time);
  s.refind.missed = !fit.count();
  const bool sliced = time > s.search->time;
  s.search.reset();
  // Do not skip the exposure at the end of an unsuccessful sweep.
  // During the initial turn this can be the only picture aligned with
  // the next reference. Start its descriptor pass on the next call.
  if (sliced && !fit.count() && !s.guide.valid && !s.chain.connected &&
      std::isfinite(s.guide.previous.yaw))
    s.search.emplace(frame, level ? s.guide.raw : s.guide.previous, time);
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
    const size_t n = std::min<size_t>(ref.points.size(), radius == 4 ? 340 : 200);
    for (size_t j = 0; j < n; j++) {
      auto &p = ref.points[j * ref.points.size() / n];
      source.push_back({p.point, p.pixel});
    }
    auto m = follow(ref.image, ref.pose, source, frame, seed, radius, 0.77);
    if (!m.empty())
      error = std::max(ref.uncertainty, error);
    all.insert(all.end(), m.begin(), m.end());
  }
  return consensus(frame.k, all, seed, false);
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

// Under quick yaw constant image velocity is a poor seed. Relative heading
// and body speed predict the approximate flow. The same PnP consensus is
// required whether or not the prediction is available.
Fit update(DTState &s, const Image &frame, double time, double &error, Prediction guess) {
  Fit flow;
  s.retention = 1;
  s.ephemeral = false;
  s.mapped = s.pivoted = false;
  s.local = {};
  s.triangulatedSigma = 0;
  s.lag = 0;
  s.proved = false;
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
  if (s.guide.previous.landing && guess.valid && (guess.camera.q * V{0, 0, 1}).y > .8) {
    auto fit = descent(s, frame, guess.camera, error);
    if (fit.count()) {
      s.drift = 0;
      s.spinError = error;
      return fit;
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

    s.local = extend(s.chain, frame, s.guide, guess.camera, time);
  }
  // Late speed readings leave the prediction behind a camera that is
  // pulling away. The last two pictures, both placed without packets,
  // give a second prediction that no packet can delay. At 3.2 m/s^2 it
  // is wrong by 3.2 cm after 0.1 s. A picture may agree with either.
  std::optional<V> ahead;
  if (guess.valid && s.last && s.glide && time - s.last->time < .15)
    ahead = s.last->pose.p + *s.glide * (time - s.last->time);
  auto expected = [&](V p) {
    return ahead && norm(p - *ahead) < norm(p - guess.camera.p) ? *ahead : guess.camera.p;
  };
  // How far readings may have trailed. Used only for a completed search
  // of every phone view, which needs no prediction to rule out a twin.
  double slack = 0;
  auto agrees = [&](Pose p) {
    return !guess.valid ||
           ((norm(p.p - guess.camera.p) <
                 0.08 + slack + std::min(0.48, s.guide.uncertainty() * 2) ||
             (ahead && norm(p.p - *ahead) < .08)) &&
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
    if (ahead && norm(*ahead - seed.p) > .03)
      seed.p = *ahead;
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
      V offset = expected(fixed.pose.p) - fixed.pose.p;
      // A single narrow overlap through a doorway can shift a good
      // track along the optical axis. Reject a correction outside both
      // the calibrated motion and the local landmark constraints.
      // A glimpse of a distant wall during a pan can fit a displaced
      // camera even with many inliers. While the recent chain is live,
      // wait for local corroboration before accepting a large correction.
      if (!slack && s.chain.bridge(time) && !s.local.fit.support() && norm(offset) > .07)
        return {};
      if (!slack && s.local.metric >= 15 && s.local.fit.cells >= 5 && norm(offset) > .07 &&
          (norm(fixed.pose.p - s.local.fit.pose.p) > .06 + 2 * s.chain.sigma() ||
           (s.local.metric >= 40 && s.local.fit.bearings >= 80 &&
            norm(fixed.pose.p - s.local.fit.pose.p) > .07)))
        return {};
      if (norm(offset) < 0.08)
        fixed.pose.p = fixed.pose.p + offset * 0.18;
    }
    s.drift = 0;
    s.spinError = error;
    return fixed;
  };
  // A pose moved by speed readings carries everything they may have left
  // out. One placed by earlier points has their error, and a tenth of the
  // step for their scale. Both hold, so take the better.
  auto trailing = [&](V p) {
    return guess.valid ? norm(p - guess.camera.p) + s.guide.lag() : 1e3;
  };
  auto carried = [&](const Observation &from, V p) {
    return from.lag > 0 ? std::min(from.lag + .1 * norm(p - from.pose.p), trailing(p)) : 0.;
  };
  if (flow.count() || (guess.valid && (!s.local.fit.support() || time - s.lastAnchor > 0.29))) {
    s.lastAnchor = time;
    auto fixed =
        lock(flow.count() ? flow.pose : (s.local.fit.support() ? s.local.fit.pose : guess.camera),
             flow.count() ? 4 : 10);
    if (fixed.count())
      return fixed;
  }
  if (guess.valid && s.chain.connected) {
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
    double lag = s.guide.lag();
    if (s.local.seen)
      lag = std::min(lag, s.local.lag);
    auto loop = s.chain.revisit(frame, guess.camera, time, lag);
    if (loop.count()) {
      // Old keyframes inherit the heading drift of their original leg.
      // Never feed that rotation back into the independent velocity
      // integral. Even two degrees would displace it 21 cm in six metres.
      // Only the immutable spin can recalibrate the heading reference.
      s.lag = s.chain.revisited;
      s.guide.follow(loop.pose.p, s.lag);
      // The old view was placed better. Wait for late readings anew, and
      // take the newer points along.
      s.guide.delay = {};
      s.guide.slid = {};
      s.guide.offset = s.lag;
      for (auto &m : s.local.landmarks)
        m.point = loop.pose.world(s.local.fit.pose.local(m.point));
      s.local.seen = false;
      s.mapped = true;
      s.drift = s.chain.sigma();
      return loop;
    }
    if (s.local.fit.support() >= 22 && s.local.fit.cells >= 5) {
      s.mapped = true;
      s.drift = s.chain.sigma();
      s.retention = std::max(s.retention, s.local.portion);
      s.lag = trailing(s.local.fit.pose.p);
      if (s.local.seen) {
        s.lag = std::min(s.lag, s.local.lag);
        s.guide.follow(s.local.fit.pose.p, s.lag);
      }
      return s.local.fit;
    }
  }
  bool found = false;
  if (!flow.count() && (s.search || !guess.valid || (s.last && !s.last->points.empty()) ||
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
    if (global.count() && !agrees(global.pose))
      slack = s.guide.lag();
    if (global.count() && agrees(global.pose)) {
      s.proved = slack > 0;
      if (s.last)
        s.retention = 0.35;
      auto fixed = lock(global.pose, 4);
      if (fixed.count())
        return fixed;
      if (!guess.valid) {
        flow = global;
        found = true;
      }
      s.proved = false;
    }
  }
  // Ordinary tracking and resection have first refusal. Only an independent
  // fresh anchor can use a carried query, with the original motion gates.
  if (!flow.count() && !s.search && !s.background.veto && !s.guide.previous.landing) {
    auto candidate = s.background.carry(s.spin);
    if (candidate && agrees(candidate->pose)) {
      auto fixed = lock(candidate->pose, 4);
      if (fixed.count()) {
        s.background.accepted(*candidate, time);
        return fixed;
      }
    }
  }
  error = std::max(error, s.spinError);
  if (flow.count() && !found)
    s.lag = carried(*s.last, flow.pose.p);
  if (!guess.valid) {
    s.drift += 0.009;
    return flow;
  }
  s.drift = s.guide.uncertainty();
  if (s.drift > 0.14)
    return {};
  // These points were placed before this picture. Report what they say.
  if (flow.count() && norm(flow.pose.p - guess.camera.p) < 0.055)
    return flow;
  if (!s.pair || time - s.pair->time > 0.24)
    return {};
  s.ephemeral = true;
  s.lag = s.guide.lag();
  return relativeMotion(*s.pair, frame, guess.camera);
}
} // namespace

DTResult dt_track(DTState *s, DTLens l, const uint8_t *y, double time, DTPrior prior, float *depth,
                  int width, int height) {
  if (s->creditTime >= 0)
    s->depthCredit = std::clamp(s->depthCredit + 3 * (time - s->creditTime), 0., 6.);
  s->creditTime = time;
  if (!s->usablePicture)
    s->background.reset();
  s->usablePicture = false;
  Image frame(l, y);
  s->still.listen(prior, time);
  s->refind.assisted = false;
  s->refind.advance(prior, time);
  if (s->last && (time - s->last->time > 0.4 || time - s->last->time < 0.001))
    loseTracks(s);
  auto travel = s->guide.travel;
  auto armOffset = flip(prior.offset);
  auto oldCentre = s->guide.centre.p - s->guide.centre.q * armOffset;
  auto guess = s->guide.advance(prior, time);
  // Integrate the body path once. Comparing the predicted camera centre
  // with a prior exposure double-counts lever motion and decoder jitter.
  if (guess.valid && s->chain.connected)
    s->chain.step(guess.camera.p - guess.camera.q * armOffset - oldCentre,
                  s->guide.calibration.calibratedDistance);
  if (s->guide.speedRejected) {
    loseTracks(s);
    s->chain.variance += 0.0016;
    s->pair.reset();
    return {};
  }
  uint64_t light = 0, change = 0;
  bool comparable = s->previous.size() == frame.pixels.size();
  for (size_t i = 0; i < frame.pixels.size(); i++) {
    light += frame.pixels[i];
    if (comparable)
      change += std::abs(frame.pixels[i] - s->previous[i]);
  }
  if (place::inset(frame) || frame.periodic() || light < 26 * frame.pixels.size() ||
      (comparable && change * 4 < frame.pixels.size())) {
    s->refind.expire();
    loseTracks(s);
    s->pair.reset();
    s->search.reset();
    return {};
  }
  s->previous = frame.pixels;
  // Fresh noise does not make an old view a new one. Pass over it as if
  // it had not come, and forget any copy that was taken for a new view.
  if (s->still.see(frame, prior, time) == Stillness::frozen) {
    if (s->last && s->last->time > s->still.suspect)
      loseTracks(s);
    return {};
  }
  s->usablePicture = true;
  if (s->still.verdict == Stillness::moved && s->still.suspect >= time)
    s->background.offer(frame, prior, time, !s->last || s->last->points.size() < 32);
  else
    s->background.reset();
  double error = 0;
  const bool resumed = !s->last, led = guess.valid && s->guide.lag() <= .5;
  auto fit = update(*s, frame, time, error, guess);
  // After a gap the search may have chosen the place. Only motion that leaves
  // less than half a metre open can confirm its choice. The launch spot can.
  if (fit.support() && prior.grounded)
    s->rooted = true;
  else if ((resumed && (!led || s->refind.assisted)) || (guess.valid && !s->guide.valid))
    s->rooted = false;
  if (guess.valid)
    s->pair = Observation{frame, guess.camera, {}, time};
  else
    s->pair.reset();
  if (!fit.support() || s->drift > 0.14) {
    // Even a view without enough tracks to publish can contain unique
    // phone descriptors. Start the all-key veto immediately, retaining
    // only a search hypothesis. It still takes three live resections.
    if (guess.valid && !prior.grounded && s->refind.trusted > -1e10)
      s->refind.unique(s->spin, frame, s->guide.raw, guess.camera, time);
    if (guess.valid && s->chain.connected && s->chain.bridge(time) && !s->chain.recent.empty()) {
      if (s->local.partial)
        s->chain.lastVisual = time;
      s->chain.unsupported += .03 * (s->guide.travel - travel);
      s->chain.append({frame, guess.camera, {}, time, s->guide.lag()}, {});
    }
    loseTracks(s);
    return {};
  }
  s->search.reset();
  double adjusted = 0;
  if (!s->ephemeral && fit.count() >= 12 && (!s->mapped || s->local.metric >= 15)) {
    V placed = fit.pose.p;
    s->window.adjust(frame, fit);
    if (s->mapped)
      adjusted = norm(fit.pose.p - placed);
    s->lag += adjusted;
  }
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
  bool followed = false;
  if (s->last) {
    auto &prev = *s->last;
    followed = s->glide && time - prev.time < .15 &&
               norm(fit.pose.p - prev.pose.p - *s->glide * (time - prev.time)) < .08;
    double dt = time - prev.time;
    V swing = arm - prev.pose.q * flip(prior.offset);
    V delta = fit.pose.p - prev.pose.p - swing;
    Rotation turn = prev.pose.q.inverse() * fit.pose.q;
    V step = fit.pose.p - prev.pose.p;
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
    s->glide.reset();
    if (s->fixed && s->lag == 0 && !s->ephemeral && dt < .15)
      s->glide = step * (1 / dt);
  }
  s->fixed = s->lag == 0 && !s->ephemeral;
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
  range /= std::max(1, fit.count());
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
  if (s->mapped) {
    double local = 0.02 + 0.012 * fit.rms + 0.015 * (1 - quality);
    error = std::hypot(local, s->drift);
  }
  double picture = error;
  if (guess.valid) {
    double lever = std::max(0., range - 2.) * fit.rms / frame.k.fx;
    error = std::hypot(error, s->disagreement) + lever;
    picture += lever;
  }
  // Unlike the terms above this is a limit, not a spread. Add it whole.
  error += s->lag / 3;
  // The measured pad discrepancy and the phone pose bound are
  // common to all points on a wall. Neither averages down with cells.
  error = std::hypot(error, s->triangulatedSigma);
  if (prior.grounded) {
    double discrepancy = norm(fit.pose.p - arm - s->pad.launch.p);
    error = std::hypot(error, std::hypot(discrepancy, s->pad.bound) / 3);
  }
  double confidence = std::min({0.96, fit.support() / 50., fit.cells / 8., 0.05 / error});
  confidence *= quality;
  // The pictures agree among themselves but not with late readings. Keep
  // the charge in the published limit, which may well refuse the lock.
  // Still correct the prediction, or it would never catch up.
  double sure = confidence;
  if (s->lag == 0 && (followed || s->proved))
    sure = quality * std::min({0.96, fit.support() / 50., fit.cells / 8.,
                               0.05 / std::hypot(picture, s->triangulatedSigma)});
  if (s->ephemeral)
    confidence = std::min(confidence, 0.35);
  // Preserve the normal optical derivative and its uncertainty while
  // collecting confirmation. No candidate can publish depth or a pose,
  // correct the map, or contribute a landmark.
  bool confirming = !prior.grounded && (s->refind.assisted || s->refind.needed(time)) &&
                    (!s->last || s->refind.confirming);
  bool hold = confirming;
  // While its calm packet ages, a still view is no new vote.
  if (confirming && s->still.verdict != Stillness::waiting && !s->ephemeral && !s->mapped &&
      s->drift == 0) {
    double unused = 0;
    auto fixed = anchor(*s, frame, fit.pose, unused);
    bool unique =
        s->refind.assisted || s->refind.unique(s->spin, frame, s->guide.raw, fit.pose, time);
    if (norm(fixed.pose.p - fit.pose.p) < .07 &&
        norm((fixed.pose.q.inverse() * fit.pose.q).v) < .04 &&
        s->refind.verify(frame, fixed, time) && unique) {
      if (sure > .5)
        hold = false;
    }
  }
  // A hint cannot bootstrap a guided search. Either the full scan
  // and the third fresh resection agree now or the proposal dies.
  if (s->refind.assisted && hold) {
    s->refind.expire();
    loseTracks(s);
    return {};
  }
  s->refind.confirming = hold;
  if (!s->mapped && s->drift == 0 && sure > .5) {
    if (!hold)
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
  // Only landmarks of the phone scan can bound the rotation. An unmoving view
  // may hide a turn that the packets report.
  double turn = std::numeric_limits<double>::infinity();
  if (!s->mapped && !s->ephemeral && s->drift == 0 && !fit.bearings && !hold) {
    turn = s->attitude.bound(frame.k, fit);
    turn += s->still.turned();
    turn += s->background.charge.turn;
    if (!(turn < .5))
      turn = std::numeric_limits<double>::infinity();
  }
  if (s->ephemeral)
    fit.inliers.clear();
  s->last = Observation{std::move(frame), fit.pose, std::move(fit.inliers), time, s->lag};
  auto &landmarks = s->local.landmarks;
  if (!s->mapped && s->drift == 0)
    landmarks = s->local.beside(s->last->points, fit.pose);
  // A verified pair keeps the recent image sequence contiguous. Reserve
  // map insertion for metric fits. Losing this image would turn a single
  // weak frame during a turn into a permanent break in the chain.
  if (s->chain.bridge(time) || s->mapped || s->drift == 0) {
    s->chain.lastVisual = time;
    // The adjustment moved this pose but none of its points, so it does not
    // add up along the chain.
    s->chain.renewed = s->mapped ? s->local.renewal - adjusted : 0;
    if (!s->ephemeral && (s->mapped || s->drift == 0))
      s->chain.append(*s->last, landmarks, error, !hold && confidence > .5);
    else
      s->chain.append(*s->last, {});
    s->chain.renewed = 0;
  }
  double relative = 0;
  if (confidence > 0.5 && s->background.charge.position == 0) {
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
          turn};
}

// A hover bridge is strictly an output. Even if a weak visual fit
// survived, its pixels and points must not become a new baseline.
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

double dt_transfer(const DTState *s) { return s->background.charge.position; }

double dt_floor(const DTState *s) {
  if (!s->last || (!s->mapped && s->drift == 0 && !s->ephemeral))
    return 0;
  double sigma = std::sqrt(s->chain.commonVariance);
  for (auto &m : s->last->points)
    sigma = std::max(sigma, m.poseSigma);
  return sigma;
}
DTStill dt_still(const DTState *s, double time) {
  return {s->still.suspect, s->still.hidden(time), s->still.rush(time)};
}
DTPlace dt_place(DTState *s, DTLens l, const uint8_t *y, double time, DTVec offset) {
  auto &proof = s->proof;
  proof.distrust(s->still.suspect);
  // Recognition after a loss needs the same slice of time.
  if (!s->search && !s->refind.audit) {
    auto &packet = s->guide.raw;
    if (s->usablePicture && s->last && !packet.grounded &&
        s->still.verdict == Stillness::moved && Stillness::fresh(packet, time) &&
        norm(packet.velocity) <= Proof::calm)
      proof.look(Image(l, y), time);
    proof.advance(s->spin);
  }
  if (!proof.answer || !s->rooted || !s->last)
    return {};
  auto &a = *proof.answer;
  Pose body = a.camera;
  body.p = a.camera.p - a.camera.q * flip(offset);
  return {1, body.ar(), a.horizontal, a.vertical, a.time, a.id};
}
int dt_confirming(const DTState *s) { return s->refind.confirming; }
void dt_commit(DTState *s, double time, double sigma, int trusted) {
  auto &c = s->chain;
  if (!trusted || s->refind.confirming) {
    if (!c.map.empty() && c.map.back().view.time == time)
      c.map.pop_back();
    return;
  }
  if (s->last)
    s->refind.remember(*s->last, s->guide.raw,
                       s->drift == 0 && !s->mapped && !s->ephemeral && sigma < .1, sigma);
  c.commit(time, sigma, s->last && s->drift == 0 && !s->mapped && !s->ephemeral);
}
double dt_projected_bound(const DTState *s, double base, double distance) {
  return 3 * std::sqrt(std::max(base * base / 9, s->chain.commonVariance) +
                       s->chain.growth(distance, s->guide.calibration.calibratedDistance));
}

DTMapStats dt_stats(const DTState *s) {
  const auto &c = s->chain;
  return {int(c.map.size()), int(s->local.landmarks.size()),
          c.loops,           s->local.fit.bearings,
          s->local.metric,   int(s->last && s->drift == 0 && !s->mapped),
          c.sinceSpin,       std::max(c.sigma(), std::sqrt(c.commonVariance)),
          s->guide.scale,    s->guide.zero,
          s->window.reason};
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
