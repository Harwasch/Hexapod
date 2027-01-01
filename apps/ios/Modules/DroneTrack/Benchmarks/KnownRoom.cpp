// Simulated. A metric wall seen again after a long circuit. The pose
// predictor is off by 2 cm, the unanchored radius is already 5.52 m.
#include "Chain.hpp"
#include "Place.hpp"
#include "Tilt.hpp"
#include <cstdio>
#include <random>
using namespace vision;

static bool circuit(bool surveyed, bool occluded = false) {
  std::mt19937 generator(431);
  std::vector<uint8_t> texture(480 * 270);
  for (auto &v : texture)
    v = generator() % 256;
  Image wall({480, 270, .625, 300. / 270, .5, .5}, texture.data());
  // Two-pixel coarse search needs optically band-limited texture.
  for (int y = 1; y < 269; ++y)
    for (int x = 1; x < 479; ++x) {
      int sum = 0;
      for (int j = -1; j <= 1; j++)
        for (int i = -1; i <= 1; i++)
          sum += texture[(y + j) * 480 + x + i];
      wall.pixels[y * 480 + x] = sum / 9;
    }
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
    // Independent read noise on each exposure. A one-frame glimpse
    // followed by an unrelated picture must not release the floor.
    for (auto &v : live.pixels)
      v = occluded && i != 0 ? generator() % 256
                             : std::clamp(int(v) + int(generator() % 9) - 4, 0, 255);
    auto fit = c.revisit(live, guess, 366 + i * .1);
    best = std::max(best, fit.count());
    if (fit.count() && fit.surveyed >= 0) {
      if (i == 0 || 3 * std::sqrt(c.commonVariance) < before)
        return false;
      c.commit(366 + i * .1, fit.surveyed, true);
    }
    if (i == 0 && 3 * std::sqrt(c.commonVariance) < before)
      return false;
  }
  double after = 3 * std::sqrt(c.commonVariance);
  std::printf("%s support %d, radius %.3f -> %.3f m\n", surveyed ? "surveyed" : "local", best,
              before, after);
  return before >= 5.51 &&
         (surveyed && !occluded ? best >= 32 && after >= .09 && after < .30 : after >= before);
}

// With f=300 px and a wall at 3 m a 1 m lateral chord is exactly
// 100 pixels. A noisy stereo estimate should improve without gaining
// the right to reset any of the shared translation uncertainty.
static bool stereoWindow() {
  std::mt19937 rng(521);
  std::vector<uint8_t> pixels(480 * 270);
  for (auto &p : pixels)
    p = rng() % 256;
  Image wall({480, 270, .625, 300. / 270, .5, .5}, pixels.data());
  Matches points;
  for (int y = 35; y < 240; y += 31)
    for (int x = 150; x < 420; x += 29) {
      Pixel p{double(x), double(y)};
      points.push_back({wall.k.ray(p) * 3.03, p, .05, .16, 1});
    }
  Observation live{wall, {}, points, 2};
  std::deque<Link> keys;
  for (int dx : {20, 45, 72, 101}) {
    auto at = wall;
    for (int y = 0; y < 270; ++y)
      for (int x = 0; x < 480 - dx; ++x)
        at.pixels[480 * y + x] = wall.pixels[480 * y + x + dx];
    Pose pose;
    pose.p.x = dx * .01;
    keys.push_back({{at, pose, {}, .01 * dx}, 0, .0064});
  }
  Chain frontier;
  frontier.map = keys;
  frontier.commonVariance = .01;
  auto sparse = live;
  sparse.points.clear();
  int added = seedFrontier(frontier, sparse);
  std::printf("frontier added %d\n", added);
  if (added < 16)
    return false;
  for (auto &point : sparse.points)
    if (point.poseSigma < .1 || std::abs(point.point.z - 3) > .05)
      return false;
  std::deque<Link> repeated(5, keys.back());
  if (bundle(live, repeated))
    return false;
  auto n = bundle(live, keys);
  int good = 0;
  for (auto &m : live.points)
    if (m.chord > .95 && m.poseSigma >= .08 && m.scaleSigma < .025 &&
        std::abs(m.point.z - 3) < .01 && m.birth == 1)
      good++;
  std::printf("stereo refined %d, precise %d of %zu\n", n, good, points.size());
  Chain c;
  c.scaleNoise = .12;
  c.step({1, 0, 0}, 0);
  auto inherited = c.commonVariance;
  c.scaleNoise = .03;
  c.step({1, 0, 0}, 0);
  return good >= 60 && c.commonVariance >= inherited + .03 * (.24 + .03);
}

// No usable prediction. All earlier keys remain competitors, including
// one at a very different position with the same appearance.
static bool placeRecognition() {
  std::mt19937 rng(159);
  std::vector<uint8_t> pixels(480 * 270);
  for (int y = 0; y < 270; ++y)
    for (int x = 0; x < 480; ++x)
      pixels[480 * y + x] = std::clamp(55 + int(rng() % 80) + ((x / 52 + y / 39) % 3) * 48, 0, 255);
  Image wall({480, 270, .625, 300. / 270, .5, .5}, pixels.data());
  Matches points;
  for (int y = 20; y < 250; y += 25)
    for (int x = 20; x < 460; x += 25) {
      Pixel p{double(x), double(y)};
      points.push_back({wall.k.ray(p) * 3, p, .09, .04, 1});
    }
  Chain c;
  c.map.push_back({{wall, {}, points, 1}, 0, .09 * .09});
  auto test = [&](bool accept, bool fixed, Image a) {
    PlaceSearch place;
    for (int i = 0; i < 3; ++i) {
      auto picture = a;
      for (auto &v : picture.pixels)
        v = std::clamp(int(v) + int(rng() % 7) - 3, 0, 255);
      auto fit = place.find(c, {}, picture, 7 + i * .1);
      if (fit.count()) {
        if (i == 0 || !accept || fit.count() < 32 || place.surveyed != fixed ||
            place.inherited < .09 || norm(fit.pose.p) > .01)
          return false;
        return true;
      }
    }
    return !accept;
  };
  if (!test(true, false, wall))
    return false;
  auto mirror = wall;
  for (int y = 0; y < 270; ++y)
    std::reverse(mirror.pixels.begin() + y * 480, mirror.pixels.begin() + y * 480 + 480);
  if (!test(false, false, mirror))
    return false;
  c.controls = c.map;
  if (!test(true, true, wall))
    return false;
  auto twin = c.map.front();
  twin.view.pose.p.x += 7;
  for (auto &m : twin.view.points)
    m.point.x += 7;
  c.map.push_back(twin);
  return test(false, false, wall);
}

// A pure nod over static texture. Recover an angular hint without
// fabricating a range. Then repeat with measured phone points.
static bool tiltTest() {
  std::mt19937 rng(217);
  std::vector<uint8_t> bytes(480 * 270);
  for (auto &v : bytes)
    v = rng() % 256;
  Image a({480, 270, .55, 264. / 270, .5, .5}, bytes.data());
  for (int y = 1; y < 269; ++y)
    for (int x = 1; x < 479; ++x) {
      int sum = 0;
      for (int j = -1; j <= 1; ++j)
        for (int i = -1; i <= 1; ++i)
          sum += bytes[(y + j) * 480 + x + i];
      a.pixels[y * 480 + x] = sum / 9;
    }
  Image b = a;
  Pose now;
  now.q = tilt(-.06);
  for (int y = 0; y < 270; ++y)
    for (int x = 0; x < 480; ++x) {
      auto p = a.k.project(now.q * a.k.ray({double(x), double(y)}));
      b.pixels[y * 480 + x] = a.k.inside(p, 1) ? a.sample(p.x, p.y) : 0;
    }
  Observation start{a, {}, {}, 0};
  Pose hint;
  hint.q = tilt(-.046);
  auto estimate = bearingTurn(start, b, hint, {});
  std::printf("turn %d residual %.5f\n", estimate.count,
              norm((estimate.seed.q.inverse() * now.q).v));
  if (estimate.count < 24 || norm((estimate.seed.q.inverse() * now.q).v) > .003 ||
      norm(estimate.seed.p) > 0)
    return false;
  // The previous exposure was rejected. A failed image cannot be
  // a witness or erase the two earlier, still fresh views.
  Chain history;
  history.recent.push_back({a, {}, Matches(32), .1});
  history.recent.push_back({b, now, Matches(32), .2});
  history.recent.push_back({b, now, {}, .3});
  auto supported = [&] {
    Local local;
    local.metric = 36;
    local.fit.inliers.resize(local.metric);
    local.fit.cells = 4;
    local.fit.rms = 1;
    local.fit.pose = now;
    angularSupport(local, history, b);
    return local.fit.bearings >= 24 && local.landmarks.empty();
  };
  if (!supported())
    return false;
  history.recent.front().time = -.5;
  if (supported())
    return false;
  history.recent.front().time = .1;
  history.recent.front().points.clear();
  if (supported())
    return false;
  std::fill(b.pixels.begin(), b.pixels.end(), 100);
  if (bearingTurn(start, b, hint, {}).count)
    return false;
  start.pose.q = tilt(-.85);
  std::vector<Reference> spin = {{start.pose, {}, .012, a, .04}};
  if (carryGround(spin, start, .06))
    return false;
  for (auto f : a.corners()) {
    V d = start.pose.q * a.k.ray(f.pixel);
    if (d.y > .5) {
      f.point = d * (2 / d.y);
      spin.front().points.push_back(f);
    }
  }
  spin.front().bound = .7;
  if (carryGround(spin, start, .06))
    return false;
  spin.front().bound = .04;
  if (carryGround(spin, start, .06) < 32)
    return false;
  for (auto &m : start.points)
    if (m.poseSigma < .06 || std::abs(m.point.y - 2) > 1e-6)
      return false;
  return true;
}

int main() {
  if (!tiltTest())
    return 1;
  if (!placeRecognition())
    return 1;
  if (!stereoWindow())
    return 1;
  bool local = circuit(false);
  bool transient = circuit(true, true);
  return circuit(true) && local && transient ? 0 : 1;
}
