#pragma once
#include "Proof.hpp"
#include "Proposal.hpp"
#include <deque>
#include <future>
#include <iterator>
#ifdef DT_PLACE_REPLAY
#include <cstdio>
#include <cstdlib>
#endif

namespace vision::place {

// The caller offers the newest usable image. There is no pending FIFO. A
// frame can pre-empt the rest between jobs but never a job already in flight.
struct Schedule {
  double ready = -1;
  unsigned left = 0;
  bool urgent = false;
  bool start(double now, bool weak, unsigned interval, double duration) {
    if (weak && !urgent)
      left = 0;
    urgent = weak;
    if (left) {
      --left;
      return false;
    }
    if (now < ready)
      return false;
    ready = now + duration;
    left = interval - 1;
    return true;
  }
};

struct Carry {
  Pose pose;
  double position = 0, turn = 0;
  double speed = 0, rate = 0, shift = 0, rotation = 0;
  bool step(Pose from, Pose to, double dt, double age, double measuredSpeed, double measuredRate,
            double translationError, double angleError) {
    double travel = norm(to.p - from.p);
    double swing = norm((from.q.inverse() * to.q).v);
    if (!(dt >= .001 && dt <= .24 && age >= dt && age <= .6 && travel <= .06 + 2 * dt &&
          swing <= .05 + 1.6 * dt && translationError >= 0 && angleError >= 0 &&
          measuredSpeed >= 0 && measuredRate >= 0))
      return false;
    speed = std::max({speed, measuredSpeed, travel / dt});
    rate = std::max({rate, measuredRate, 2 * std::asin(swing) / dt});
    shift += translationError;
    rotation += angleError;
    position = shift + speed * age;
    turn = rotation + rate * age;
    pose = to;
    return std::isfinite(position + turn);
  }
};

struct Exposure {
  Image frame;
  DTPrior packet;
  double time;
};

// A rapid turn can shift a patch outside the fine search. A coarse fit
// only predicts centres. Count and measure residuals at full resolution.
inline Image half(const Image &image) {
  auto k = image.k;
  std::vector<uint8_t> compact(k.w / 2 * (k.h / 2));
  for (int y = 0; y < k.h / 2; ++y)
    for (int x = 0; x < k.w / 2; ++x) {
      auto p = image.pixels.data() + 2 * (y * k.w + x);
      compact[y * (k.w / 2) + x] = (p[0] + p[1] + p[k.w] + p[k.w + 1]) / 4;
    }
  return Image({k.w / 2, k.h / 2, k.fx / k.w, k.fy / k.h, (k.cx + .5) / k.w, (k.cy + .5) / k.h},
               compact.data());
}

// Use fixed metric points independent of the gradient correspondences.
// Check every intervening picture, including the newest. Neither integrated
// packets nor a motion estimate without a metric fit can carry an answer.
inline std::optional<Carry> transfer(const std::vector<Reference> &spin,
                                     const std::deque<Exposure> &history, const Candidate &answer,
                                     double stamp) {
  if (!answer.unique() || answer.best.count() * 3 < answer.proposed || answer.best.count() < 14 ||
      answer.best.cells < 5 || history.empty() ||
      !(history.back().time > stamp && history.back().time - stamp <= .6))
    return {};
  auto it = std::find_if(history.begin(), history.end(), [&](auto &x) { return x.time == stamp; });
  if (it == history.end())
    return {};
  auto strong = [](const Fit &fit) {
    return fit.count() >= 24 && fit.cells >= 5 && fit.rms <= 1.48;
  };
  // A single scanned wall, or a scale error at one centre, can agree
  // perfectly with its own projection. Require agreement from another view.
  bool corroborated = false;
  for (auto &other : answer.others)
    if (other.cells >= 4 && norm(other.pose.p - answer.best.pose.p) < .07 &&
        norm((other.pose.q.inverse() * answer.best.pose.q).v) < .04)
      corroborated = true;
  if (!corroborated)
    return {};
  // Survey errors are correlated within a reference. Use the cleanest
  // well-supported metric resection for tracking the intervening motion.
  // The foreground still runs its ordinary, independent multi-view anchor.
  Fit fit;
  // Bound foreground verification work even on a large scan. All views
  // have already competed in both orientations in the background.
  std::vector<std::pair<double, size_t>> nearest;
  for (size_t i = 0; i < spin.size(); ++i) {
    auto &pose = spin[i].pose;
    double angle = norm((pose.q.inverse() * answer.best.pose.q).v);
    if (angle <= .45)
      nearest.emplace_back(angle + .04 * norm(pose.p - answer.best.pose.p), i);
  }
  std::sort(nearest.begin(), nearest.end());
  for (size_t j = 0; j < std::min<size_t>(8, nearest.size()); ++j) {
    auto &view = spin[nearest[j].second];
    Matches points;
    size_t stride = (view.points.size() + 199) / 200;
    for (size_t i = 0; i < view.points.size(); i += stride)
      points.push_back({view.points[i].point, view.points[i].pixel});
    auto m = follow(view.image, view.pose, points, it->frame, answer.best.pose, 4, .8);
    auto pose = consensus(it->frame.k, m, answer.best.pose, false);
    if (strong(pose) && pose.count() * 2 >= int(m.size()) && pose.count() > fit.count())
      fit = std::move(pose);
  }
  if (!strong(fit) || norm(fit.pose.p - answer.best.pose.p) > .07 ||
      norm((fit.pose.q.inverse() * answer.best.pose.q).v) > .04)
    return {};
  Carry carried;
  while (std::next(it) != history.end()) {
    const auto &a = *it, &b = *std::next(it);
    double dt = b.time - a.time;
    auto prediction = predict(fit.pose, a.packet, b.packet, dt);
    auto seed = prediction.valid ? prediction.camera : fit.pose;
    Matches subset;
    size_t stride = (fit.inliers.size() + 179) / 180;
    for (size_t i = 0; i < fit.inliers.size(); i += stride)
      subset.push_back(fit.inliers[i]);
    auto pairs = follow(a.frame, fit.pose, subset, b.frame, seed, 12, .78);
    auto moved = consensus(b.frame.k, pairs, seed, false);
    if (!strong(moved) || moved.count() * 2 < int(pairs.size())) {
      auto k = b.frame.k;
      if (k.w != a.frame.k.w || k.h != a.frame.k.h || k.w % 2 || k.h % 2 || k.h < 128)
        return {};
      auto low = half(a.frame), next = half(b.frame);
      auto small = subset;
      for (auto &m : small)
        m.pixel = {(m.pixel.x - .5) / 2, (m.pixel.y - .5) / 2};
      auto coarse = follow(low, fit.pose, small, next, seed, 14, .78);
      auto pilot = consensus(next.k, coarse, seed, false);
      if (pilot.count() < 14 || pilot.cells < 5)
        return {};
      pairs = follow(a.frame, fit.pose, subset, b.frame, pilot.pose, 4, .78);
      moved = consensus(k, pairs, pilot.pose, false);
      if (!strong(moved) || moved.count() * 2 < int(pairs.size()))
        return {};
    }
    auto spread = Proof::spread(b.frame.k, moved);
    if (!spread)
      return {};
    // Keep the larger observed speed/turn and add the full chord error,
    // including the tracker's carried scale allowance, at each step.
    double speed = 0, rate = 0;
    if (Stillness::fresh(a.packet, a.time) && Stillness::fresh(b.packet, b.time)) {
      for (auto *p : {&a.packet, &b.packet})
        if (std::isfinite(norm(p->velocity)))
          speed = std::max(speed, norm(p->velocity));
      if (prediction.valid)
        rate = 2 * std::asin(std::min(1., norm((fit.pose.q.inverse() * seed.q).v))) / dt;
    }
    double motion =
        std::hypot(spread->first, spread->second) + .1 * norm(moved.pose.p - fit.pose.p);
    double angular = 3 * std::max(.5, moved.rms) / std::min(b.frame.k.fx, b.frame.k.fy);
    if (!carried.step(fit.pose, moved.pose, dt, b.time - stamp, speed, rate, motion, angular))
      return {};
    fit = std::move(moved);
    ++it;
  }
  return carried;
}

struct Background {
  std::vector<View> map;
  std::deque<Exposure> history;
  Schedule cadence;
  bool veto = false;
  std::optional<Carry> carry(const std::vector<Reference> &spin) const {
    if (!answer)
      return {};
    return transfer(spin, history, *answer, source);
  }
  void accepted(const Carry &result, double now) {
    charge = result;
#ifdef DT_PLACE_REPLAY
    std::fprintf(stderr, "carry %.9f %.9f %.9f %.9f\n", now, now - source, charge.position,
                 charge.turn);
#endif
  }
  std::optional<Candidate> answer;
  double source = -1, submitted = -1;
  Carry charge;
  // Destruction joins before releasing the immutable map. The worker has no
  // pointer to any tracker state, including the history and the current pose.
  std::future<Candidate> job;
#ifdef DT_PLACE_REPLAY
  double completion = -1;
#endif

  void reset() {
    submitted = source = -1;
    history.clear();
    answer.reset();
    cadence = {};
#ifdef DT_PLACE_REPLAY
    // A discarded job still occupies its slot until the simulated finish.
    if (job.valid())
      cadence.ready = completion;
#endif
    charge = {};
    veto = false;
  }

  void add(const Image &image, Pose pose, Camera lens, const float *depth) {
    if (job.valid()) {
      reset();
      job.wait();
      job = {};
    }
    auto keys = extract(image);
    metric(keys, image.k, lens, depth, pose);
    keys.shrink_to_fit();
    map.push_back({pose, std::move(keys)});
  }

  void offer(const Image &frame, DTPrior packet, double now, bool weak) {
    charge = {};
    veto = false;
    answer.reset();
    if (packet.grounded || map.empty()) {
      reset();
      return;
    }
    if (!history.empty() && !(now > history.back().time && now - history.back().time <= .24))
      reset();
    if (history.size() == 8)
      history.pop_front();
    history.push_back({frame, packet, now});
    if (job.valid()) {
#ifdef DT_PLACE_REPLAY
      if (now < cadence.ready) {
        if (cadence.left)
          --cadence.left;
        return;
      }
#endif
      if (job.wait_for(std::chrono::seconds(0)) == std::future_status::timeout)
        return;
      auto result = job.get();
      if (submitted >= 0 && now > submitted && now - submitted <= .6) {
        answer = std::move(result);
        source = submitted;
      }
    }
    // Desktop p95 at 8/26/47/72/79 keys. ESTIMATE: 3x, reserving 40 ms
    // for tracking and 20 ms for map and decode in each 100 ms period.
    double cpu = map.size() <= 8    ? 10.90
                 : map.size() <= 26 ? 21.03
                 : map.size() <= 47 ? 34.10
                 : map.size() <= 72 ? 47.10
                                    : 49.71;
    unsigned interval = 1;
    auto policy = std::launch::async;
#ifdef DT_PLACE_REPLAY
    // Availability follows the recording clock even when replaying faster
    // than real time. The very same search is evaluated at collection.
    policy = std::launch::deferred;
    if (auto n = std::getenv("PLACE_EVERY"))
      interval = std::clamp(std::atoi(n), 1, 3);
    if (auto cap = std::getenv("PLACE_CAP"); cap && *cap == '1') {
      if (submitted < 0)
        for (auto &v : map)
          budget(v.keys, map.size());
      if (auto ms = std::getenv("PLACE_CAP_MS"); ms && map.size() > 8)
        cpu = std::max(0., std::atof(ms));
    }
#endif
    double service = cpu * .003 / .4;
#ifndef DT_PLACE_REPLAY
    // A completed job can be consumed immediately. Pace new starts when tracking is healthy.
    if (weak)
      cadence.ready = now;
#endif
    if (!cadence.start(now, weak, interval, service))
      return;
#ifdef DT_PLACE_REPLAY
    completion = cadence.ready;
    std::fprintf(stderr, "start %.9f\n", now);
#endif
    submitted = now;
    try {
      job = std::async(policy, [&views = map, query = frame] { return search(views, query); });
    } catch (const std::system_error &) {
      // No worker available. The foreground tracker still owns this frame.
      submitted = -1;
    }
  }
};
} // namespace vision::place
