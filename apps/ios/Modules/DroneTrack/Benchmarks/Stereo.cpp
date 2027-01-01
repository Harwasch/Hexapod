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

// Isolate the acceptance gates from triangulation. Only the second
// exposure is damaged. The first must not be able to vouch for it.
void correspondenceChecks() {
  auto now = view(0, 0, 0);
  Pixel p{240, 135};
  auto &im = now.image;
  auto ref = now;
  Epipolar a(now, {}, {}), b(ref, {}, {});
  a.match = b.match = p;
  a.margin = .25;
  auto accepts = [&](double range, double difference, bool parallax = true) {
    return a.agrees(b, im, p, Patch(im, p), range, difference, .99, parallax);
  };
  assert(accepts(3, .04));
  assert(!accepts(3, .06));
  assert(!accepts(13, .04));
  a.margin = .12;
  assert(accepts(2, 0));
  assert(!accepts(3, 0));
  a.margin = .25;

  // Identical centre, unrelated surroundings.
  auto &pixels = ref.image.pixels;
  const int c = 135 * width + 240;
  for (int j = -6; j <= 6; ++j)
    for (int i = -6; i <= 6; ++i)
      if (std::max(std::abs(i), std::abs(j)) > 1)
        pixels[c + j * width + i] = 128;
  assert(!accepts(2, 0));

  // Keep the sparse samples exactly, corrupt the intervening pixels.
  pixels = im.pixels;
  for (int j = -3; j <= 3; ++j)
    for (int i = -3; i <= 3; ++i)
      if (i % 2 || j % 2)
        pixels[c + j * width + i] = 0;
  assert(!accepts(2, 0));

  // A strong edge, shifted brightness, and a progressively noisier
  // second match. Exercise the gap between ordinary and edge support.
  bool tested = false;
  for (int noise = 2; noise <= 60; noise += 2) {
    for (int j = -6; j <= 6; ++j)
      for (int i = -6; i <= 6; ++i) {
        const int n = c + j * width + i;
        im.pixels[n] = (i < 0 ? 48 : 120) + grain(i, 100 + j, 1);
        pixels[n] = im.pixels[n] + 20 + noise * (grain(i, 200 + j, 1) - 32) / 32;
      }
    Patch patch(im, p);
    if (b.supports(patch, .80) && !b.supports(patch, .88) && b.supports(Patch(im, p, .5), .75, 1)) {
      assert(!accepts(2, 0));
      tested = true;
    }
  }
  assert(tested);

  // Period two gives a perfect forward score and multiple reverse hits.
  for (int j = -12; j <= 12; ++j)
    for (int i = -12; i <= 12; ++i)
      im.pixels[c + j * width + i] = (i % 2 ? 64 : 128) + grain(0, j + 20, 1);
  pixels = im.pixels;
  assert(accepts(2, 0));
  assert(!accepts(2, 0, false));
  // Two identical, widely separated candidates on the epipolar line.
  ref.pose.p.x = .25;
  for (int dx : {20, 40})
    for (int j = -6; j <= 6; ++j)
      for (int i = -6; i <= 6; ++i)
        pixels[c + j * width + i - dx] = im.pixels[c + j * width + i];
  double quality = 0;
  Epipolar repeat(ref, now.pose, im.k.ray(p));
  assert(repeat.search(Patch(im, p), quality) == 0 && quality > .99);
}

// A grid with integer centres and non-overlapping footprints. Translate
// the texture independently of the pose to simulate a second surface.
namespace {
constexpr int cols = 11, rows = 5, pitch = 31, w = cols * pitch, h = rows * pitch;
constexpr int site = cols * rows / 2, centre = w * h / 2;
Observation plane(int baseline, int disparity) {
  std::vector<uint8_t> pixels(w * h);
  for (int y = 0; y < h; ++y)
    for (int x = 0; x < w; ++x)
      pixels[y * w + x] = 50 + 2 * grain(x + disparity, y, 1);
  Pose pose;
  pose.p.x = baseline * 3. / 264;
  return {Image({w, h, 264. / w, 264. / h, .5, .5}, pixels.data()), pose, {}, 1 - baseline * .01};
}
struct Grid {
  Window window;
  Observation now = plane(0, 0);
  float z[cols * rows] = {};
  double run() { return window.measure(now, z, cols, rows, .01); }
};
} // namespace

void gridChecks() {
  Grid normal;
  normal.window.history = {plane(20, 20), plane(13, 13)};
  assert(normal.run() > 0 && normal.z[site] > 0);
  for (bool collar : {false, true}) {
    Grid g;
    g.window.history = normal.window.history;
    // Flatten a quadrant, or just a 5x5 region outside the patch.
    for (auto *o : {&g.now, &g.window.history.front(), &g.window.history.back()}) {
      if (!collar) o->image.k.cy = 0;
      int shift = int(std::round(o->pose.p.x * 264 / 3));
      for (int j = 0; j <= (collar ? 4 : 6); ++j)
        for (int i = 0; i <= (collar ? 4 : 6); ++i)
          o->image.pixels[centre - shift + i + j * w - (collar ? 10 * (w + 1) : 0)] = 128;
    }
    assert(g.run() > 0 && !g.z[site]);
  }
  for (int depth : {3, 6}) {
    Grid g;
    g.window.history = {plane(20 * depth / 3, 20), plane(13 * depth / 3, 13)};
    // Leave only one textured site. Nearby it survives matching but
    // cannot establish frame quality. Far away it must not give range.
    for (int i = 0; i < w * h; ++i)
      if (std::abs(i % w - w / 2) > 14 || std::abs(i / w - h / 2) > 14)
        g.now.image.pixels[i] = 128;
    assert(g.run() == 0);
    assert((g.z[site] > 0) == (depth == 3));
    if (depth == 6)
      assert(std::abs(g.window.possible[site] - 6) < .1);
  }
  Grid stale;
  stale.window.history = {plane(10, 10), plane(35, 0), plane(20, 20)};
  stale.window.history.front().time = -2;
  assert(stale.run() == 0);
}

void targetedChecks() {
  // A blank longest baseline forces the distance-targeted pass. Its
  // partner lives only in the archive, unavailable to the short retry.
  for (int damage = 0; damage <= 3; ++damage) {
    Grid g;
    int scale = damage == 3 ? 3 : 1;
    g.window.history = {plane(35, 0), plane(20, 20 * scale)};
    g.window.archive = {plane(13, 13 * scale)};
    auto &pixels = g.window.archive.front().image.pixels;
    for (int j = -7; j <= 7; ++j)
      for (int i = -7; i <= 7; ++i) {
        auto &v = pixels[centre - 13 + j * w + i];
        if (damage == 1)
          v += 20;
        if (damage == 2 && (i % 2 || j % 2) && std::max(std::abs(i), std::abs(j)) > 1)
          v = 0;
      }
    if (damage != 3)
      assert(g.run() > 0);
    else
      g.run();
    assert((g.z[site] > 0) == (damage == 0));
  }

  // Long pair sees a disputed foreground (1.5 m), targeted pair a
  // convincing wall at 3 m. Never silently replace the warning.
  Grid g;
  g.window.lastDepth = .6; // Do not retry the entire picture with a different primary pair.
  g.window.history = {plane(22, 44), plane(14, 26)};
  g.window.archive = {plane(20, 20), plane(13, 13)};
  g.run();
  assert(!g.z[site] && g.window.possible[site] > 0);
}

void warningLifetime() {
  // The sparse foreground conflict is the only evidence. The archive
  // offers an even wider pair with no correspondence at this site.
  Grid g;
  g.window.history = {plane(22, 44), plane(14, 26)};
  g.window.archive = {plane(35, 0), plane(26, 0)};
  assert(g.run() == 0);
  assert(g.window.possible[site] > 0 && !g.z[site]);
  g.now.time += 3;
  assert(g.run() == 0);
  assert(!g.window.possibleData(cols * rows));
}

int main() {
  warningLifetime();
  correspondenceChecks();
  gridChecks();
  targetedChecks();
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
