#include "Gradient.hpp"
#include <cstdio>
#include <ctime>

using namespace vision;
using namespace vision::place;

static double cpu() {
  timespec t;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);
  return t.tv_sec * 1e3 + t.tv_nsec * 1e-6;
}

int main(int argc, char **) {
  std::vector<Image> images;
  DTLens lens{480, 270, .81, 1.44, .5, .5};
  std::vector<uint8_t> pixels(480 * 270);
  for (int i = 0; i < 144; ++i) {
    if (fread(pixels.data(), 1, pixels.size(), stdin) != pixels.size())
      return 1;
    images.emplace_back(lens, pixels.data());
  }
  std::vector<Keys> map;
  for (int i = 0; i < 79; ++i) {
    auto keys = extract(images[i]);
    for (auto &k : keys)
      k.point = images[i].k.ray(k.pixel) * 2;
    keys.shrink_to_fit();
    map.push_back(std::move(keys));
  }
  for (int n : {8, 26, 47, 72, 79}) {
    size_t bytes = 0, count = 0;
    for (int i = 0; i < n; ++i) {
      if (argc == 1)
        budget(map[i], n);
      bytes += sizeof(Keys) + map[i].capacity() * sizeof(Key);
      count += map[i].size();
    }
    std::vector<double> ms[4];
    int support = 0, solves = 0;
    for (int i = 79; i < 144; ++i) {
      auto &frame = images[i];
      double start = cpu();
      auto keys = extract(frame);
      double features = cpu();
      Index direct(keys, 0), mirror(keys, 480);
      std::vector<Matches> matches;
      for (int j = 0; j < n; ++j) {
        matches.push_back(direct.match(map[j]));
        matches.push_back(mirror.match(map[j]));
      }
      double search = cpu();
      for (auto &m : matches) {
        solves += m.size() >= 10;
        support += consensus(frame.k, m, Pose{}, true).count();
      }
      double end = cpu();
      if (i > 79) {
        ms[0].push_back(features - start);
        ms[1].push_back(search - features);
        ms[2].push_back(end - search);
        ms[3].push_back(end - start);
      }
    }
    printf("%d views %zu features %zu bytes %d solves %d inliers\n", n, count, bytes, solves,
           support);
    for (auto &v : ms) {
      std::sort(v.begin(), v.end());
      printf("  %.3f / %.3f / %.3f\n", v[31], v[60], v.back());
    }
  }
}
