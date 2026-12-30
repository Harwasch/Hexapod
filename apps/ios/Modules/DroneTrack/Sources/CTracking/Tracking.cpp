#include "Features.hpp"
using namespace vision;

struct DTState {
  std::vector<Reference> spin;
  std::vector<uint8_t> previous;
};
DTState *dt_create() { return new DTState; }
void dt_free(DTState *s) { delete s; }
void dt_reset(DTState *s) { s->previous.clear(); }
int dt_add(DTState *s, DTLens l, const uint8_t *y, DTLens dl, const float *depth, DTPose ar,
           double uncertainty) {
  Camera k(l);
  Pose pose(ar);
  auto points = lift(Image(k, y).corners(), k, Camera(dl), depth, pose);
  if (points.size() < 12)
    return 0;
  s->spin.push_back({pose, std::move(points), uncertainty});
  return 1;
}

DTResult dt_track(DTState *s, DTLens l, const uint8_t *y, double time) {
  Camera k(l);
  Image frame(k, y);
  if (s->previous == frame.pixels)
    return {};
  s->previous = frame.pixels;
  auto live = frame.corners();
  if (live.size() < 20)
    return {};
  std::vector<Fit> fits;
  int best = 0;
  double error = 0;
  for (auto &ref : s->spin) {
    Matches m = associate(ref, live);
    Fit fit = consensus(k, m, ref.pose, true);
    if (fit.count() < 10 || fit.cells < 4 || fit.count() * 3 < int(m.size()))
      continue;
    if (fits.empty() || fit.count() > fits[best].count()) {
      best = int(fits.size());
      error = ref.uncertainty;
    }
    fits.push_back(std::move(fit));
  }
  if (fits.empty())
    return {};
  auto &fit = fits[best];
  for (auto &other : fits) {
    if (other.count() * 2 >= fit.count() && (norm(other.pose.p - fit.pose.p) > 0.15 ||
                                             norm((other.pose.q.inverse() * fit.pose.q).v) > 0.08))
      return {};
  }
  if (fit.cells < 5 || fit.count() < 14)
    return {};
  return {fit.pose.ar(), 0.02 + error + fit.rms * 0.015, std::min(0.95, fit.count() / 36.),
          fit.count()};
}
