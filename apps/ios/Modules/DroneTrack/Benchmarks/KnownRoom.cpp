// Simulated. A metric wall seen again after a long circuit. The pose
// predictor is off by 2 cm, the unanchored radius is already 5.52 m.
#include "Chain.hpp"
#include <cstdio>
#include <random>
using namespace vision;

static bool circuit(bool surveyed) {
  std::mt19937 generator(431);
  std::vector<uint8_t> texture(480 * 270);
  for (auto &v : texture)
    v = generator() % 256;
  Image wall({480, 270, .625, 300. / 270, .5, .5}, texture.data());
  Matches points;
  for (int y = 26; y < 250; y += 26)
    for (int x = 24; x < 460; x += 35) {
      Pixel pixel{double(x), double(y)};
      points.push_back({wall.k.ray(pixel) * (2 + .25 * ((x + y) % 3)), pixel});
    }
  Chain c;
  c.close({}, {}, 0, 0);
  c.append({wall, {}, points, 0}, points, .03, true);
  c.commit(0, .03, surveyed);
  c.step({30.62, 0, 0}, 0);
  c.step({-30.62, 0, 0}, 0);
  double before = 3 * std::sqrt(c.commonVariance);
  Pose guess;
  guess.p.x = .02;
  int best = 0;
  for (int i = 0; i < 3; ++i) {
    auto live = wall;
    live.pixels[200 + i] ^= 127;
    auto fit = c.revisit(live, guess, 366 + i * .1);
    best = std::max(best, fit.count());
  }
  double after = 3 * std::sqrt(c.commonVariance);
  std::printf("%s support %d, radius %.3f -> %.3f m\n", surveyed ? "surveyed" : "local", best,
              before, after);
  return before >= 5.51 && (surveyed ? best >= 32 && after >= .09 && after < .30 : after >= before);
}

int main() {
  bool local = circuit(false);
  return circuit(true) && local ? 0 : 1;
}
