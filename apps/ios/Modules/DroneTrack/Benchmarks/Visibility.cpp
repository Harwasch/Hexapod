// Offline observability test. Use the true pose to centre patch searches,
// never to add an observation to the online tracker or count a lock.
#include "Field.hpp"
#include "Survey.hpp"
#include <cstdio>
#include <fstream>
#include <iostream>
using namespace vision;
static Image half(const Image &a) { return reduced(a); }
struct Audit {
  Matches m;
  bool cells[60 * 34] = {};
  void add(const Match &x, const Camera &k) {
    auto &used = cells[int(x.pixel.y * 34 / k.h) * 60 + int(x.pixel.x * 60 / k.w)];
    if (!used)
      m.push_back(x);
    used = true;
  }
  void report(const Camera &k, Pose pose) {
    Fit fit = consensus(k, m, pose, false);
    printf(",%zu,%d,%d,%.3f", m.size(), fit.count(), fit.cells, fit.rms);
  }
};
int main(int argc, char **argv) {
  if (argc != 3)
    return 2;
  std::ifstream keys(argv[1], std::ios::binary), live(argv[2], std::ios::binary);
  auto value = [&]() {
    double d;
    if (!keys.read((char *)&d, 8))
      std::exit(2);
    return d;
  };
  DTLens k{480, 270, value(), value(), value(), value()}, dk = k;
  dk.width = 96;
  dk.height = 54;
  int count = value();
  std::vector<Reference> spin, small;
  std::vector<uint8_t> pixels(480 * 270);
  std::vector<float> z(96 * 54);
  Survey phone;
  for (int i = 0; i < count; ++i) {
    Pose pose(DTPose{{value(), value(), value()}, value(), value(), value(), value()});
    double t = value(), error = value();
    if (!keys.read((char *)pixels.data(), pixels.size()) ||
        !keys.read((char *)z.data(), z.size() * 4))
      return 2;
    Image frame(k, pixels.data());
    phone.add(frame, pose, Camera(dk), z.data(), t, error);
    auto add = [&](std::vector<Reference> &refs, const Image &im) {
      auto m = lift(im.corners(), im.k, Camera(dk), z.data(), pose);
      refs.push_back({pose, std::move(m), .012, im, error});
    };
    add(spin, frame);
    add(small, half(frame));
  }
  phone.build();
  std::vector<Observation> climb;
  std::optional<Observation> last;
  DTPose p;
  int index;
  puts("i,features,paired,visible,spinMatches,spinInliers,spinCells,spinRMS,halfMatches,"
       "halfInliers,halfCells,halfRMS,planeMatches,planeInliers,planeCells,planeRMS,longMatches,"
       "longInliers,longCells,longRMS,climbMatches,climbInliers,climbCells,climbRMS,"
       "combinedMatches,combinedInliers,combinedCells,combinedRMS,distant,offAxis,outScale,baseGround,lower");
  while (std::cin >> index >> p.p.x >> p.p.y >> p.p.z >> p.x >> p.y >> p.z >> p.w) {
    if (!live.read((char *)pixels.data(), pixels.size()))
      return 2;
    Image frame(k, pixels.data()), reducedFrame = half(frame);
    Pose pose(p);
    Audit direct, coarse, ground, far, ascend;
    int visible = 0, bearings = 0, paired = 0, offAxis = 0, outScale = 0, baseGround = 0, lower = 0;
    if (last) {
      auto grid = sites(frame);
      for (auto u : grid) {
        Patch patch(frame, u);
        auto match = trace(*last, pose, frame.k.ray(u), patch);
        paired += match.pixel.x > 0;
        if (match.pixel.x && match.disparity < 2 && u.y < frame.k.h * .5)
          ++bearings;
      }
    }
    for (auto set : {&spin, &small})
      for (auto &r : *set) {
        bool outside = norm((pose.q.inverse() * r.pose.q).v) > .6;
        bool full = set == &spin;
        const Image &picture = full ? frame : reducedFrame;
        Matches points;
        for (auto &m : r.points) {
          V q = pose.local(m.point);
          if (q.z < .25)
            continue;
          auto u = picture.k.project(q);
          if (!picture.k.inside(u, 12))
            continue;
          if (outside) {
            offAxis += full;
            continue;
          }
          points.push_back({m.point, m.pixel});
          if (!full)
            continue;
          ++visible;
          double scale = r.image.k.fx * q.z / (frame.k.fx * r.pose.local(m.point).z);
          outScale += !(scale > .4 && scale < 2.5);
          baseGround += m.point.y - pose.p.y > .5;
          lower += u.y >= .75 * frame.k.h;
          if (m.point.y - pose.p.y > .5) {
            auto patch = planePatch(r, m.point, pose, frame.k, u);
            if (patch.find(frame, u, 4, .80))
              ground.add({m.point, u}, frame.k);
          }
        }
        for (auto &m : follow(r.image, r.pose, points, picture, pose, 4, .8))
          (full ? direct : coarse).add(m, picture.k);
      }
    for (auto &r : phone.keys) {
      Matches a;
      for (auto &m : r.points)
        if (m.range >= 5)
          a.push_back({r.pose.p + m.ray * m.range, m.pixel});
      for (auto &m : follow(r.image, r.pose, a, frame, pose, 4, .8))
        far.add(m, frame.k);
    }
    for (auto &r : climb)
      for (auto &m : follow(r.image, r.pose, r.points, frame, pose, 4, .8))
        ascend.add(m, frame.k);
    if (index % 6 == 0 && index <= 110) {
      Observation now{frame, pose, {}, double(index)};
      for (auto &r : climb) {
        if (norm(r.pose.p - pose.p) < .16)
          continue;
        for (auto u : sites(frame)) {
          Patch patch(frame, u);
          if (patch.energy < 2100)
            continue;
          Epipolar line(r, pose, frame.k.ray(u));
          double inv = line.search(patch), prec = 0;
          if (inv > 0 && (inv = line.triangulate(patch, inv, prec)) > 0)
            now.points.push_back({pose.world(frame.k.ray(u) * (1 / inv)), u});
        }
        if (now.points.size() > 120)
          break;
      }
      climb.push_back(std::move(now));
    }
    printf("%d,%zu,%d,%d", index, frame.corners().size(), paired, visible);
    direct.report(frame.k, pose);
    coarse.report(reducedFrame.k, pose);
    ground.report(frame.k, pose);
    far.report(frame.k, pose);
    ascend.report(frame.k, pose);
    Audit combined;
    for (const auto *obs : {&direct, &ground, &far, &ascend})
      for (auto m : obs->m)
        combined.add(m, frame.k);
    for (auto m : coarse.m) {
      m.pixel = {m.pixel.x * 2 + .5, m.pixel.y * 2 + .5};
      combined.add(m, frame.k);
    }
    combined.report(frame.k, pose);
    printf(",%d,%d,%d,%d,%d\n", bearings,offAxis,outScale,baseGround,lower);
    last = Observation{frame, pose, {}, double(index)};
  }
}
