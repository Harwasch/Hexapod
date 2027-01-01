// Simulated stereo regression. Build like Benchmarks/Reach.cpp.
#include "Stereo.hpp"
#include <cassert>
using namespace vision;

namespace {
constexpr int w = 480, h = 270;
constexpr int width = 32, height = 18;
constexpr int column = 10, row = 8;

Observation plane(int shift, bool hidden) {
  // A fronto-parallel plane with one weakly textured corner of one
  // patch. Reverse that corner when the reference view occludes it.
  std::vector<uint8_t> pixels(w * h);
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      unsigned hash = unsigned(x + shift) * 2654435761u ^ unsigned(y) * 2246822519u;
      int value = int(((hash ^ (hash >> 16)) * 3266489917u) >> 25) - 64;
      int dx = x + shift - (column * 15 + 7), dy = y - (row * 15 + 7);
      if (dx >= 2 && dx <= 6 && dy >= 2 && dy <= 6)
        value /= hidden ? -4 : 4;
      pixels[y * w + x] = uint8_t(128 + value);
    }
  }
  Pose pose;
  pose.p.x = shift * 3. / 264;
  return {Image({w, h, 264. / w, 264. / h, .5, .5}, pixels.data()), pose, {}, 1 - shift * .025};
}

double measure(bool far, bool near, bool simulated = true) {
  Window window;
  window.simulated = simulated;
  window.append(plane(16, far));
  window.append(plane(10, near));
  auto now = plane(0, false);
  float depths[width * height] = {};
  double sigma = window.measure(now, depths, width, height, .01);
  // A doubtful patch must still report the obstacle.
  assert(std::abs(depths[row * width + column] - 3) < .1);
  assert(sigma > 0 && sigma <= .25);
  return sigma;
}
} // namespace

int main() {
  assert(measure(false, false) < .1);
  assert(measure(true, true, false) < .1);
  assert(measure(true, false) < .1);
  assert(measure(false, true) < .1);
  // At ten pixels of disparity, losing two pixels increases the
  // inferred range by 10/8 - 1. Other good rays cannot dilute it.
  assert(2 * measure(true, true) >= .25);
}
