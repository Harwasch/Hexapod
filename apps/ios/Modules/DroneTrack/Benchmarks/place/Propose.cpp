#include "Proposal.hpp"
#include <cstdio>
#include <cstdlib>
#include <stdexcept>

using namespace vision;
using namespace vision::place;
template <typename T> void read(T *p, size_t count, FILE *file = stdin) {
  if (fread(p, sizeof(T), count, file) != count)
    throw std::runtime_error("short stream");
}
struct Learned {
  Keys keys;
  std::vector<std::array<float, 64>> descriptors;
  explicit Learned(FILE *f) {
    uint32_t n;
    read(&n, 1, f);
    if (n > 384)
      throw std::runtime_error("too many features");
    descriptors.resize(n);
    for (unsigned i = 0; i < n; ++i) {
      float xy[2];
      read(xy, 2, f);
      Key k{};
      k.pixel = {xy[0], xy[1]};
      k.rank = i;
      keys.push_back(k);
      read(descriptors[i].data(), 64, f);
    }
  }
  Matches match(const Learned &reference) const {
    Matches m;
    std::vector<int> owners(keys.size(), -1);
    std::vector<double> distances(keys.size(), 2);
    for (auto &k : reference.keys) {
      int best = -1;
      double first = 2, second = 2;
      for (auto &q : keys) {
        double d = 0;
        for (int j = 0; j < 64; ++j) {
          double v = descriptors[q.rank][j] - reference.descriptors[k.rank][j];
          d += v * v;
        }
        if (d < first) {
          second = first;
          first = d;
          best = q.rank;
        } else
          second = std::min(second, d);
      }
      if (best < 0 || first * 4 >= second * 3 || first >= distances[best])
        continue;
      distances[best] = first;
      if (owners[best] < 0) {
        owners[best] = m.size();
        m.emplace_back();
      }
      m[owners[best]] = {k.point, keys[best].pixel};
    }
    return m;
  }
};

// Bench-only analogue of the tracker optical floor, no motion, no carried
// points and no prior. Never passed into the tracker or a control output.
static double limit(const Fit &fit, Camera k, double sigma) {
  double range = 0;
  for (auto &m : fit.inliers)
    range += fit.pose.local(m.point).z;
  range /= fit.count();
  double geometry = range * (sigma + fit.rms / k.fx) / std::sqrt(std::max(1., fit.cells / 2.));
  double quality = 1 / (1 + .16 * fit.rms * fit.rms);
  return 3 * std::max(.01, .008 + geometry + .025 * (1 - quality));
}

int main(int argc, char **) {
  FILE *features = nullptr;
  if (argc > 1) {
    features = fopen(getenv("PLACE_FEATURES"), "rb");
    if (!features)
      return 1;
  }
  double h[14];
  read(h, 14);
  DTLens flight{480, 270, h[6], h[7], h[8], h[9]}, phone{640, 480, h[10], h[11], h[12], h[13]};
  std::vector<uint8_t> pixels(640 * 480);
  std::vector<float> depth(640 * 480);
  std::vector<View> map;
  std::vector<Learned> other;
  for (int i = 0; i < int(h[2]); ++i) {
    double t[8];
    read(t, 8);
    Pose pose(DTPose{{t[1], t[2], t[3]}, t[4], t[5], t[6], t[7]});
    read(pixels.data(), pixels.size());
    read(depth.data(), depth.size());
    Image frame(phone, pixels.data());
    if (features)
      other.emplace_back(features);
    if (lift(frame.corners(), frame.k, Camera(phone), depth.data(), pose).size() < 12) {
      if (features)
        other.pop_back();
      continue;
    }
    map.push_back({pose, features ? Keys{} : extract(frame)});
    metric(features ? other.back().keys : map.back().keys, frame.k, Camera(phone), depth.data(),
           pose);
  }
  for (auto &v : map)
    budget(v.keys, map.size());
  for (int i = 0; i < int(h[3]); ++i) {
    double t[10];
    read(t, 10);
    read(pixels.data(), 480 * 270);
    Image frame(flight, pixels.data());
    Candidate candidate;
    if (features) {
      if (getenv("PLACE_MASK")[i] != '1')
        continue;
      for (bool mirror : {false, true}) {
        Learned live(features);
        auto k = frame.k;
        if (mirror)
          k.cx = k.w - 1 - k.cx;
        for (size_t j = 0; j < map.size(); ++j)
          candidate.vote(consensus(k, live.match(other[j]), map[j].pose, true), mirror);
      }
    } else
      candidate = search(map, frame);
    const auto &fit = candidate.best;
    if (!candidate.unique())
      continue;
    auto a = fit.pose.ar();
    printf("p %d %.12g %.12g %.12g %.12g %.12g %.12g %.12g %.12g\n", i, limit(fit, frame.k, h[5]),
           a.p.x, a.p.y, a.p.z, a.x, a.y, a.z, a.w);
  }
  printf("end %d\n", int(h[3]));
}
