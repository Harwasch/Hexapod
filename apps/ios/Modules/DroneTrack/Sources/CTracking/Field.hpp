#pragma once
#include <optional>
#include "Chain.hpp"

namespace vision {
// A second timescale for broad views. Absolute registration has stricter
// requirements than measuring rotation. A distant edge may constrain a
// turn but can never become a point or establish absolute position.
struct Field {
  Window stereo;
  std::optional<Observation> last;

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
    if (result.valid) {
      // Window positions share a common anchor. Relative scale error
      // and common-frame heading uncertainty remain in the depth error.
      result.relative =
          stereo.measure(current, depth, width, height, scaleNoise, speedNoise, yawNoise);
      stereo.append(current, 24);
    }
    last = std::move(current);
    return result;
  }
};
} // namespace vision
