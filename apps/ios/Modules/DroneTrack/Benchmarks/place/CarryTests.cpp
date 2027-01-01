#include "Background.hpp"
#include <cassert>
#include <cstdio>

using namespace vision;
using namespace vision::place;

int main() {
  // A worker taking 2.5 picture periods must never queue the intervening frames.
  Schedule s;
  assert(s.start(0, true, 1, .25));
  assert(!s.start(.1, true, 1, .25));
  assert(!s.start(.2, false, 1, .25));
  assert(s.start(.3, true, 1, .25));
  assert(!s.start(.4, true, 1, .25));
  assert(s.start(.6, true, 1, .25));
  for (unsigned n : {1, 2, 3}) {
    Schedule test;
    for (unsigned i = 0; i < 12; ++i)
      assert(test.start(i * .1, true, n, .04) == (i % n == 0));
  }
  Schedule busy;
  assert(busy.start(1, false, 3, .02));
  assert(busy.start(1.1, true, 3, .02)); // loss pre-empts idle pacing
  Carry carry;
  Pose p, q;
  q.p.x = .04;
  q.q = tilt(.03);
  assert(carry.step(p, q, .1, .1, .6, .5, .01, .02));
  assert(carry.position >= .01 + .6 * .1);
  assert(carry.turn >= .02 + .5 * .1);
  assert(carry.step(q, p, .1, .2, .3, .2, .01, .02));
  assert(carry.position >= .02 + .6 * .2);
  assert(carry.turn >= .04 + .5 * .2);
  assert(!carry.step(p, q, .1, .61, .3, .2, .01, .02));
  assert(!carry.step(p, q, .26, .26, .3, .2, .01, .02));
  assert(!carry.step(p, q, 0, .1, .3, .2, .01, .02));
  assert(!carry.step(p, q, .1, .1, .3, .2, NAN, .02));
  q.p.x = 2;
  assert(!carry.step(p, q, .1, .1, .3, .2, .01, .02));
  Fit a, b;
  a.inliers.resize(32);
  b.inliers.resize(32);
  b.pose = q;
  Candidate c;
  c.vote(a, false);
  assert(c.unique());
  c.vote(b, false);
  assert(!c.unique());
  Candidate d;
  d.vote(a, false);
  d.vote(a, true);
  assert(!d.unique());
  // Actual non-deferred worker. Wait on the test side only, so machine
  // speed cannot make a late result look like one for the new exposure.
  std::vector<uint8_t> raw(80 * 60, 0);
  Image image({80, 60, .6, .8, .5, .5}, raw.data());
  Background large;
  for (int i = 0; i < 79; ++i)
    large.map.push_back({p, Keys(384)});
  large.prepare();
  size_t total = 0;
  for (const auto &view : large.map) {
    assert(!view.keys.empty());
    total += view.keys.size();
  }
  assert(total <= 4096);
  Background bg;
  bg.map.emplace_back();
  bg.offer(image, {}, 1, false);
  assert(bg.job.valid() && !bg.answer);
  bg.job.wait();
  bg.offer(image, {}, 1.1, true);
  assert(bg.answer && bg.source == 1 && bg.submitted == 1.1);
  bg.reset();
  bg.job.wait();
  bg.offer(image, {}, 1.2, false);
  assert(!bg.answer && bg.submitted == 1.2 && bg.history.size() == 1);
  bg.job.wait();
  bg.offer(image, {}, 1.9, true);
  assert(!bg.answer && bg.history.size() == 1);
  puts("Cadence, replacement, ageing, motion, expiry, twin and mirror checks passed");
}
