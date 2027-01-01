// Synthetic stereo with textured strips at 1.5 m against a wall at 3 m.
// Coordinates are integer camera pixels. All three exposures share a lens.
#include "Stereo.hpp"
#include <cassert>

using namespace vision;

namespace {
constexpr int width = 480, height = 270;
int grain(int x, int y, int size) {
  unsigned a = unsigned((x + 10000) / size) * 2654435761u ^ unsigned(y / size) * 2246822519u;
  return int(((a ^ (a >> 16)) * 3266489917u) >> 26);
}

Observation view(int shift, int edge, int span) {
  std::vector<uint8_t> pixels(width * height);
  for (int y = 0; y < height; ++y)
    for (int x = 0; x < width; ++x) {
      int u = x + 2 * shift;
      bool front = edge <= u && u < edge + span;
      if (!front)
        u -= shift;
      pixels[y * width + x] = (front ? 32 : 155) + (grain(u, y, 4) + grain(u, y, 9)) * 3 / 5;
    }
  Pose pose;
  pose.p.x = shift * 3. / 264;
  return {Image({width, height, 264. / width, 264. / height, .5, .5}, pixels.data()),
          pose,
          {},
          1 - shift * .02};
}
} // namespace

void pausedAfterTranslation() {
  Window window;
  for (int i = 0; i < 16; ++i) {
    auto prior = view(std::max(0, 20 - 5 * i), 200, 80);
    prior.time = i * .125;
    window.append(prior);
  }
  auto now = view(0, 200, 80);
  now.time = 2;
  float depth[64 * 36] = {};
  const auto phase = window.nextPhase;
  auto sigma = window.measure(now, depth, 64, 36, .012);
  assert(sigma > 0 && sigma <= .1);
  assert(now.points.empty() && window.nextPhase == phase);
  assert(std::count_if(depth, depth + 64 * 36, [](float d) { return d > 0; }) >= 16);

  // Once those distinct positions are stale, neither hovering nor
  // rotating about the optical centre can supply another measurement.
  now.time = 2.5;
  std::fill_n(depth, 64 * 36, 0);
  assert(window.measure(now, depth, 64, 36, .012) == 0);
  assert(std::count_if(depth, depth + 64 * 36, [](float d) { return d > 0; }) == 0);
}

void stalePartner() {
  // An old second baseline can survive in the live deque after sparse
  // delivery. Test both orderings and the distance-targeted search.
  for (int stale : {10, 16}) {
    Window window;
    for (int shift : {16, 10}) {
      auto ref = view(shift, 200, 80);
      ref.time = shift == stale ? 0.99 : 2.5;
      if (shift == stale)
        window.history.push_front(ref);
      else
        window.history.push_back(ref);
    }
    auto now = view(0, 200, 80);
    now.time = 3;
    float depth[64 * 36] = {};
    assert(window.measure(now, depth, 64, 36, .012) == 0);
    auto chosen = window.reference(now, 3, stale, 7, .05, 1, .21);
    assert(chosen && chosen->time == 2.5);
  }
}

void distantPlane() {
  Window window;
  constexpr double metres = 12;
  // Translation parallel to the image plane. The live pair sees only
  // four and two pixels of disparity. An earlier pair resolves the plane.
  for (int shift : {20, 13, 4, 2}) {
    auto ref = view(shift, 0, 0);
    ref.pose.p.x = shift * metres / 264;
    ref.time = 4 - shift * .1;
    if (shift > 4)
      window.retire(ref);
    else
      window.append(ref);
  }
  auto now = view(0, 0, 0);
  now.time = 4;
  window.lastDepth = 3.6;
  float depth[64 * 36] = {};
  double sigma = window.measure(now, depth, 64, 36, .012);
  assert(sigma > 0 && sigma <= .10);
  assert(std::count_if(depth, depth + 64 * 36, [](float z) { return std::abs(z - metres) < 1; }) >=
         16);
  assert(now.points.empty());
}

void distantSupport() {
  float z[7 * 5] = {};
  z[13] = 14;
  z[14] = 14; // Adjacent in storage, across the image in the grid.
  z[12] = 4;
  assert(!Window::hasNeighbour(z, 7, 5, 13));
  z[18] = 13.5;
  assert(Window::hasNeighbour(z, 7, 5, 13));
  assert(Window::hasNeighbour(z, 7, 5, 18));
}

int main() {
  distantSupport();
  distantPlane();
  stalePartner();
  pausedAfterTranslation();
  for (int span : {5, 12, 80}) {
    int inside = 0, covered = 0, tentative = 0;
    for (int left = 190; left < 220; ++left) {
      Window window;
      window.append(view(16, left, span));
      window.append(view(10, left, span));
      auto current = view(0, left, span);
      float out[64 * 36] = {};
      double sigma = window.measure(current, out, 64, 36, .01);
      assert(sigma > 0 && sigma <= .1);
      const float *hints = window.possibleData(64 * 36);
      assert(hints && !window.possibleData(1));
      bool visible = false, seen = false;
      for (int i = 0; i < 64 * 36; i++) {
        double x = (i % 64 + .5) * 7.5 - .5;
        bool close = left <= x && x < left + span;
        visible |= close;
        if (hints[i]) {
          assert(!out[i] && hints[i] > 0 && hints[i] <= Epipolar::nearLimit);
          tentative++;
        }
        // This wall ray sits 3.25 pixels past the strip. Its original
        // patch followed the strip and reported 1.47 m. An unsupported
        // site must stay zero, never a sentinel for open space.
        if (left == 190 && span == 5 && i == 538)
          assert(out[i] == 0);
        if (out[i] == 0)
          continue;
        if (std::abs(out[i] - (close ? 1.5 : 3.)) > 2 * sigma * out[i]) {
          assert(!close);
          continue;
        }
        seen |= close;
      }
      inside += visible;
      covered += seen;
    }
    assert(inside > 0 && covered == inside && tentative > 0);
  }
}
