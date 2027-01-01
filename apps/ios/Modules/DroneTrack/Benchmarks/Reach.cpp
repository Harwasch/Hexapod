// Simulated. A positive control and three separate ways to reach a twin.
// No image production or timer mocks. Build with the same C++17 headers.
#include "Refind.hpp"
#include <cassert>
using namespace vision;

static DTPrior hover(int tick) {
  DTPrior p{};
  p.order = tick + 1;
  p.received = 1 + tick * .1 - .03;
  return p;
}

static Pose wall(double distance, double yaw) {
  Pose p{};
  p.p.x = distance;
  p.q = {{0, std::sin(yaw / 2), 0}, std::cos(yaw / 2)};
  return p;
}

int main() {
  auto p = hover(0);
  Reach r;
  r.reset({}, 1, p, .03);
  for (int i = 1; i <= 11; ++i)
    assert(r.advance(hover(i), 1 + i * .1));
  assert(r.excludes(wall(2, 3), {}));
  assert(!r.excludes(wall(2, 1.9), {})); // yaw error at both endpoints
  assert(!r.excludes(wall(1, 3), {}));   // zero can hide displacement
  assert(!r.excludes(wall(3, 0), {}));   // a parallel rival always vetoes
  for (int i = 12; i <= 30; ++i) {
    if (!r.advance(hover(i), 1 + i * .1))
      break;
    assert(i < 30);
  }

  // Expiry latches even when the next packet and pictures look good.
  for (int fault = 0; fault < 7; ++fault) {
    Refind memory;
    Image image(DTLens{32, 18, .6, 1, .5, .5}, std::vector<uint8_t>(576, 64).data());
    Observation o{image, {}, Matches(80), 1};
    memory.remember(o, p, true, .03);
    assert(memory.level);
    auto bad = hover(1);
    switch (fault) {
    case 0:
      bad.yaw = 1.57;
      break;
    case 1:
      bad.yaw = std::acos(-1.);
      break;
    case 2:
      bad.received -= .13;
      break;
    case 3:
      bad.order = p.order;
      break;
    case 4:
      bad.velocity.x = .2;
      break;
    case 5:
      bad.velocity.y = NAN;
      break;
    case 6:
      bad.yaw = NAN;
      break;
    }
    memory.advance(bad, 1.1);
    memory.advance(hover(2), 1.2);
    memory.remember(o, hover(2), false, .03);
    assert(!memory.level);
    o.time = 1.3;
    memory.remember(o, hover(3), true, .03);
    assert(memory.level);
  }
}
