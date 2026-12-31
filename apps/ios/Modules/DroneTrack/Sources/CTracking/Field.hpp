#pragma once
#include "Chain.hpp"
#include <optional>

namespace vision {
// On descent a horizontal surface is foreshortened differently in
// the two views. Resample the spin patch on the live pixel grid using
// the plane through each landmark. A wrong plane simply fails NCC.
// No generated point can enter the pose fit.
inline Patch planePatch(const Reference &ref, V point, Pose pose, const Camera &k, Pixel p) {
  Patch patch;
  int squares = 0;
  for (int j = -3; j <= 3; ++j)
    for (int i = -3; i <= 3; ++i) {
      V d = pose.q * k.ray({p.x + 2 * i, p.y + 2 * j});
      if (d.y < .25)
        return {};
      V q = ref.pose.local(pose.p + d * ((point.y - pose.p.y) / d.y));
      if (q.z < .2)
        return {};
      auto pixel = ref.image.k.project(q);
      if (!ref.image.k.inside(pixel, 1))
        return {};
      int v = int(ref.image.sample(pixel.x, pixel.y) + .5);
      patch.values[j + 3][i + 3] = int16_t(v);
      patch.sum += v;
      squares += v * v;
    }
  patch.energy = squares - patch.sum * patch.sum / 49.;
  return patch;
}

inline Fit returningView(const std::vector<Reference> &spin, const Image &frame, Pose seed,
                         double &error) {
  Matches matches;
  int tried = 0;
  for (const auto &ref : spin) {
    if (norm(ref.pose.p - seed.p) > 5 || norm((ref.pose.q.inverse() * seed.q).v) > .45)
      continue;
    const size_t stride = (ref.points.size() + 239) / 240;
    for (size_t i = 0; i < ref.points.size(); i += stride) {
      auto point = ref.points[i].point;
      if (point.y - seed.p.y < 1 || point.y - ref.pose.p.y < .6)
        continue;
      V q = seed.local(point);
      if (q.z < .4 || point.y - seed.p.y <= .35 * norm(q))
        continue;
      Pixel p = frame.k.project(q);
      if (!frame.k.inside(p, 20))
        continue;
      auto patch = planePatch(ref, point, seed, frame.k, p);
      if (patch.find(frame, p, 10, .80)) {
        matches.push_back({point, p});
        error = std::max(error, ref.uncertainty);
      }
      if (++tried == 600)
        break;
    }
    if (tried == 600)
      break;
  }
  return consensus(frame.k, matches, seed, false);
}

// A second timescale for broad views. Absolute registration has stricter
// requirements than measuring rotation. A distant edge may constrain a
// turn but can never become a point or establish absolute position.
struct Field {
  Window stereo;
  std::optional<Observation> last;

  // Use exclusively landmarks triangulated before this exposure.
  // One vote per live patch even if it appears in several old images.
  // A heading measurement or a stereo depth on its own is not a pose.
  void resect(DTField &result, const Observation &now) const {
    Matches all;
    int budget = 540;
    const auto &k = now.image.k;
    std::array<bool, 60 * 34> used{};
    for (auto it = stereo.history.rbegin(); it != stereo.history.rend() && budget > 0; ++it) {
      if (now.time - it->time > 2.5)
        break;
      if (it->points.empty() || norm((it->pose.q.inverse() * now.pose.q).v) > .16)
        continue;
      Matches selected;
      size_t n = std::min<size_t>(std::min(budget, 180), it->points.size());
      for (size_t i = 0; i < n; ++i)
        selected.push_back(it->points[i * it->points.size() / n]);
      budget -= int(n);
      auto matches = follow(it->image, it->pose, selected, now.image, now.pose, 4, .82);
      for (auto &m : matches) {
        auto &seen = used[int(m.pixel.y * 34 / k.h) * 60 + int(m.pixel.x * 60 / k.w)];
        if (!seen) {
          all.push_back(m);
          seen = true;
        }
      }
    }
    if (all.size() < 24)
      return;
    auto fit = consensus(k, all, now.pose, false);
    if (fit.count() < 24 || fit.count() * 2 < int(all.size()) || fit.cells < 5 || fit.rms > 1.48 ||
        norm(fit.pose.p - now.pose.p) > .07 || norm((fit.pose.q.inverse() * now.pose.q).v) > .02)
      return;
    result.inliers = fit.count();
    result.rms = fit.rms;
    result.cells = fit.cells;
    result.resection = fit.pose.ar();
    result.valid = 1;
  }

  DTField measure(Observation current, double scaleNoise, double speedNoise, double yawNoise,
                  float *depth, int width, int height) {
    DTField result{};
    if (!last || current.time - last->time > .24 || current.time <= last->time) {
      stereo = {};
      last = std::move(current);
      return result;
    }
    auto &old = *last;
    auto &frame = current.image;
    auto &k = frame.k;
    auto &pose = current.pose;
    auto grid = sites(frame);
    std::vector<double> angles;
    unsigned cells = 0, bands = 0;
    double residual = 0;
    // Include the upper field and horizon even when nearby grass
    // fills the bottom. Fit the signed horizontal rotation left over
    // after removing translation along each measured epipolar line.
    size_t stride = std::max<size_t>(1, (grid.size() + 167) / 168);
    for (size_t i = 0; i < grid.size(); i += stride) {
      Pixel p = grid[i];
      Patch patch(frame, p);
      V ray = k.ray(p);
      auto match = trace(old, pose, ray, patch);
      if (!match.pixel.x)
        continue;
      cells |= 1u << (int(4 * p.x / k.w) + 4 * int(3 * p.y / k.h));
      result.matches++;
      residual += match.residual;
      if (match.rho > .10 || match.disparity > 3)
        continue;
      Epipolar ep(old, pose, ray);
      V r = ep.direction + ep.offset * match.rho;
      V observed = old.image.k.ray(match.pixel);
      double dyaw = std::atan2(observed.x, observed.z) - std::atan2(r.x, r.z);
      if (std::abs(dyaw) > .01)
        continue;
      angles.push_back(dyaw);
      bands |= 1u << int(p.x * 6 / k.w);
    }
    result.distant = int(angles.size());
    result.valid =
        result.matches >= 24 && __builtin_popcount(cells) >= 5 && residual < 1.25 * result.matches;
    result.angularError = 1;
    if (result.valid && angles.size() >= 12 && __builtin_popcount(bands) >= 3) {
      std::sort(angles.begin(), angles.end());
      result.yaw = angles[angles.size() / 2];
      result.angularError =
          std::hypot(1 / k.fx, angles[3 * angles.size() / 4] - angles[angles.size() / 4]);
    }
    // Three-view depth may provide evidence on a different timescale
    // than adjacent flow. Require coverage across the image before
    // using this as a fresh observation. Never count depth as a fix.
    // At long range, leaves and blades of grass move between pixel
    // centres. Band-limit both stereo images before sampling a patch
    // on the two-pixel grid. Test sky and contrast on the original.
    Observation filtered = current;
    const int w = k.w;
    for (int y = 1; y < k.h - 1; ++y)
      for (int x = 1; x < w - 1; ++x) {
        auto p = frame.pixels.data() + y * w + x;
        filtered.image.pixels[y * w + x] =
            uint8_t((16 * p[0] + 4 * (p[1] + p[-1] + p[w] + p[-w]) + p[-w - 1] + p[-w + 1] +
                     p[w - 1] + p[w + 1] + 18) /
                    36);
      }
    resect(result, filtered);
    if (result.matches >= 8 || result.inliers > 0) {
      // Window positions share a common anchor. Relative scale error
      // and common-frame heading uncertainty remain in the depth error.
      result.relative =
          stereo.measure(filtered, depth, width, height, scaleNoise, speedNoise, yawNoise, &frame);
      if (result.relative > 0 && !result.valid) {
        unsigned regions = 0;
        for (int y = 0; y < height; ++y)
          for (int x = 0; x < width; ++x)
            if (depth[y * width + x] > 0)
              regions |= 1u << (4 * x / width + 4 * (3 * y / height));
        result.valid = __builtin_popcount(regions) >= 5;
      }
    }
    result.landmarks = int(filtered.points.size());
    stereo.append(filtered, 24);
    if (result.relative > 0 && !result.valid) {
      result.relative = 0;
    }
    last = std::move(current);
    return result;
  }
};
} // namespace vision
