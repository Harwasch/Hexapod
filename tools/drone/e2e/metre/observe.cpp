// Linux diagnostic only. Link around, never replace, the real dt_track.
// The private DTState definition comes verbatim from this build's source.
// No state writes, extra registrations or alterations to the return value.
#include "State.hpp"
#include <cstdio>
#include <cstdlib>
extern "C" DTResult __real_dt_track(DTState *, DTLens, const uint8_t *, double, DTPrior,
                                    float *, int, int);
extern "C" DTResult __wrap_dt_track(DTState *s, DTLens lens, const uint8_t *y, double t,
                                    DTPrior prior, float *map, int w, int h) {
  auto result = __real_dt_track(s, lens, y, t, prior, map, w, h);
  const char *path = std::getenv("SORTIE_TERMS");
  if (!path || !s || !s->last || result.confidence <= .5)
    return result;
  FILE *file = std::fopen(path, "a");
  if (!file)
    std::abort();
  const auto &view = *s->last;
  const auto &k = view.image.k;
  double range = 0;
  bool occupied[12] = {};
  int cells = 0;
  for (const auto &m : view.points) {
    range += view.pose.local(m.point).z;
    int index = int(4 * m.pixel.x / k.w) + 4 * int(3 * m.pixel.y / k.h);
    if (index >= 0 && index < 12 && !occupied[index]) {
      occupied[index] = true;
      cells++;
    }
  }
  range /= std::max(size_t(1), view.points.size());
  double gx = 0, gy = 0;
  for (int j = 1; j < k.h; j += 3) {
    for (int i = 1; i < k.w; i += 3) {
      auto px = view.image.pixels.data() + j * k.w + i;
      gx += std::abs(px[0] - px[-1]);
      gy += std::abs(px[0] - px[-k.w]);
    }
  }
  double detail = std::min(1., std::min(gx, gy) * 9 / (2.5 * view.image.pixels.size()));
  int written = std::fprintf(
      file, "%.17g,%.17g,%.17g,%d,%d,%d,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,position easier than real\n",
      t, result.error, result.confidence, result.support, cells, int(s->mapped), range,
      s->spinError, s->drift, s->disagreement, s->triangulatedSigma, dt_floor(s), detail,
      s->retention, k.fx);
  if (std::fclose(file) || written < 0)
    std::abort();
  return result;
}
