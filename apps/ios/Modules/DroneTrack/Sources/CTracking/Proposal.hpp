#pragma once
#include "Gradient.hpp"

namespace vision::place {
// Use exactly the phone depth mask of the original scan. The search never
// creates points in the tracking map. Only the candidate pose may leave it.
inline void metric(Keys &keys, Camera camera, Camera z, const float *depth, Pose pose) {
  Features samples;
  for (auto &k : keys)
    samples.push_back({k.pixel, {}});
  auto lifted = lift(samples, camera, z, depth, pose);
  size_t j = 0;
  for (auto &k : keys) {
    if (j < lifted.size() && k.pixel.squared(lifted[j].pixel) == 0) {
      k.point = lifted[j].point;
      keys[j++] = k;
    }
  }
  keys.resize(j);
}

struct Candidate {
  Fit best;
  int reflected = 0, proposed = 0;
  std::vector<Fit> others;

  void vote(Fit fit, bool mirror, int pairs = 0) {
    if (mirror) {
      reflected = std::max(reflected, fit.count());
      return;
    }
    if (fit.count() < 8)
      return;
    if (fit.count() > best.count()) {
      proposed = pairs;
      std::swap(best, fit);
    }
    if (fit.count())
      others.push_back(std::move(fit));
  }
  bool unique() const {
    if (!best.count() || 2 * reflected >= best.count())
      return false;
    for (auto &other : others)
      if (other.count() * 2 >= best.count() &&
          (norm(best.pose.p - other.pose.p) > .15 ||
           norm((best.pose.q.inverse() * other.pose.q).v) > .08))
        return false;
    return true;
  }
};

struct View {
  Pose pose;
  Keys keys;
};

inline Candidate search(const std::vector<View> &map, const Image &frame) {
  auto live = extract(frame);
  Candidate result;
  for (bool mirror : {false, true}) {
    auto camera = frame.k;
    if (mirror)
      camera.cx = camera.w - 1 - camera.cx;
    Index index(live, mirror ? camera.w : 0);
    for (auto &ref : map) {
      auto matches = index.match(ref.keys);
      result.vote(consensus(camera, matches, ref.pose, true), mirror, matches.size());
    }
  }
  return result;
}
} // namespace vision::place
