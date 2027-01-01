#pragma once
#include "Patch.hpp"
#include <deque>

namespace vision {
struct Observation {
  Image image;
  Pose pose;
  Matches points;
  double time;
};

// A point at optical depth z along ray r projects as R*r + t/z.
// Search in inverse depth to keep samples roughly one pixel apart.
struct Epipolar {
  const Image &image;
  V direction, offset;
  Pixel match{};
  double margin = 0;
  static constexpr double depthMargin = .18;
  Epipolar(const Observation &view, Pose current, V ray)
      : image(view.image), direction(view.pose.q.inverse() * (current.q * ray)),
        offset(view.pose.local(current.p)) {}

  // Refine off the line too, to detect occlusion and bad correspondences.
  double triangulate(const Patch &patch, double inverse, double &precision, double &quality) {
    V h = direction + offset * inverse;
    if (h.z <= 0.25 || direction.z <= 0.25)
      return 0;
    Pixel p = image.k.project(h);
    double peak;
    if (!patch.find(image, p, 2, .74, &peak))
      return 0;
    V ray = image.k.ray(p);
    V a = cross(direction, ray), b = cross(offset, ray);
    if (dot(b, b) < 1e-5)
      return 0;
    double rho = -dot(a, b) / dot(b, b);
    V projected = direction + offset * rho;
    if (!(rho > 0 && rho < 3 && projected.z > 0.25 && image.k.project(projected).squared(p) < 1.5))
      return 0;
    double disparity = std::sqrt(image.k.project(direction).squared(p));
    if (disparity < 7)
      return 0;
    quality = std::min(quality, peak);
    match = p;
    precision = 1 / disparity;
    return rho;
  }

  double search(const Patch &patch, double &quality) {
    if (direction.z <= 0.25)
      return 0;
    const Camera &k = image.k;
    double pixels = norm(cross(direction, offset)) * k.fx / (direction.z * direction.z);
    if (pixels < 8)
      return 0;
    double step = std::max(0.004, 1 / pixels);
    double best = 0, other = 0, winner = 0;
    Pixel peak{};
    // Start at the least disparity that could pass triangulation.
    // Range follows the projected baseline, not a room-size distance.
    for (double rho = std::min(.025, 6. / pixels); rho < 3; rho += std::max(step, 0.055 * rho)) {
      V h = direction + offset * rho;
      if (h.z < 0.5 || h.z > 1.6)
        continue;
      Pixel p = k.project(h);
      if (!k.inside(p, 7))
        continue;
      double score = patch.at(image, int(p.x + 0.5), int(p.y + 0.5));
      bool separate = p.squared(peak) > 12;
      if (score > best) {
        if (separate)
          other = best;
        best = score;
        peak = p;
        winner = rho;
      } else if (separate)
        other = std::max(other, score);
    }
    quality = best;
    margin = best - other;
    if (best < .72 || margin < .065)
      return 0;
    return winner;
  }

  // At a silhouette a strong edge can carry the correlation even if
  // the pixel we would clear belongs to the other surface. Give samples
  // close to the centre luma more weight in both means and the NCC.
  bool supports(const Patch &patch) const {
    double sum = 0, sx = 0, sy = 0, xx = 0, xy = 0, yy = 0;
    for (int j = -3; j <= 3; ++j)
      for (int i = -3; i <= 3; ++i) {
        double x = patch.values[j + 3][i + 3];
        double y = image.sample(match.x + 2 * i, match.y + 2 * j);
        double d = x - patch.values[3][3];
        double w = 1 / (12 * 12 + d * d);
        sum += w;
        sx += w * x;
        sy += w * y;
        xx += w * x * x;
        xy += w * x * y;
        yy += w * y * y;
      }
    xx -= sx * sx / sum;
    yy -= sy * sy / sum;
    xy -= sx * sy / sum;
    return xx > 0 && yy > 0 && xy > .78 * std::sqrt(xx * yy);
  }
};

// A roofline can correlate perfectly on two baselines while the centre
// pixel sees sky. Require signal above read noise on every side of the
// sampled pixel. A uniform or softly shaded quadrant vetoes this depth.
inline bool surrounded(const Image &image, Pixel p) {
  if (!image.k.inside(p, 7))
    return false;
  auto center = image.pixels.data() + int(p.y + .5) * image.k.w + int(p.x + .5);
  for (int u : {-1, 1})
    for (int v : {-image.k.w, image.k.w}) {
      bool texture = false;
      for (int j = 0; j < 6 && !texture; j++)
        for (int i = 0; i < 6; i++) {
          auto pixel = center + j * v + i * u;
          if (std::abs(pixel[0] - pixel[u]) >= 12 || std::abs(pixel[0] - pixel[v]) >= 12) {
            texture = true;
            break;
          }
        }
      if (!texture)
        return false;
    }
  return true;
}

// A patch straddling a tree and sky can move exactly with the tree.
// In a wide view check an extended collar for flat gaps. Near the
// horizon also reject thin slivers by requiring signal inside the
// match, away from the edge that drove correlation.
inline bool interior(const Image &image, Pixel p, V direction, bool field) {
  // A sliver of sky between terrain and a far tree can be narrower
  // than a patch. Limit height-error amplification on horizontal
  // surfaces to three across the whole texture neighbourhood.
  if (!field && direction.y > 0.25 * norm(direction))
    return true;
  if (field && direction.y <= norm(direction) / 3 + 12 / image.k.fy)
    return false;
  // A wall rim can also contaminate a fully registered view. Check
  // beyond both sides of the patch wherever the sky could be in view.
  const bool grazing = direction.y < 0.45 * norm(direction);
  const int radius = grazing ? 12 : 8;
  if (!image.k.inside(p, radius + 3))
    return false;
  const int w = image.k.w;
  auto center = image.pixels.data() + int(p.y + .5) * w + int(p.x + .5);
  for (int j = -radius; j <= radius; j += 4)
    for (int i = -radius; i <= radius; i += 4) {
      int low = 255, high = 0;
      auto a = center + j * w + i;
      for (int v = -2; v <= 2; ++v)
        for (int u = -2; u <= 2; ++u) {
          int x = a[v * w + u];
          low = std::min(low, x);
          high = std::max(high, x);
        }
      if (high - low < 13)
        return false;
    }
  return true;
}

inline int localContrast(const Image &image, Pixel p) {
  if (!image.k.inside(p, 4))
    return 0;
  int w = image.k.w;
  auto center = image.pixels.data() + int(p.y + .5) * w + int(p.x + .5);
  int low = 255, high = 0;
  for (int j : {-3, 0, 3})
    for (int i : {-3, 0, 3}) {
      int x = center[j * w + i];
      low = std::min(low, x);
      high = std::max(high, x);
    }
  return high - low;
}

struct Window {
  std::deque<Observation> history;
  int nextPhase = 0;
  double lastDepth = -1e10, lastTracks = -1e10;
  unsigned attempts = 0;
  // First failed depth gate for recording diagnostics. The optical pose
  // and the depth measurement have separate acceptance criteria.
  enum Reason {
    noLock,
    cadence,
    shortBaseline,
    noOverlap,
    noSecondView,
    noMatch,
    measured,
    uncertain,
    flatPatch
  };
  Reason reason = noLock;
  void append(const Observation &view, size_t capacity = 12) {
    if (!history.empty() && view.time - history.back().time < 0.12)
      return;
    if (history.size() >= capacity)
      history.pop_front();
    history.push_back(view);
  }

  // Three-view local bundle. Pose increments alternate with inverse depths
  // along the current rays. Fixed LiDAR points anchor scale and the original
  // metric triangulations provide a prior where the spin is out of sight.
  void adjust(const Image &frame, Fit &fit) {
    if (history.size() < 3)
      return;
    struct Track {
      V ray;
      double depth;
      Match first, second;
    };
    auto &a = history[history.size() - 3], &b = history.back();
    if (norm(a.pose.p - fit.pose.p) < 0.03)
      return;
    std::vector<Track> tracks;
    size_t stride = std::max(size_t(1), fit.inliers.size() / 100);
    for (size_t i = 0; i < fit.inliers.size(); i += stride) {
      auto &m = fit.inliers[i];
      V x = a.pose.local(m.point), y = b.pose.local(m.point);
      if (x.z < 0.2 || y.z < 0.2)
        continue;
      Pixel u = a.image.k.project(x), v = b.image.k.project(y);
      Patch patch(frame, m.pixel);
      if (!patch.find(a.image, u, 2, 0.84) || !patch.find(b.image, v, 2, 0.84))
        continue;
      tracks.push_back(
          {frame.k.ray(m.pixel), fit.pose.local(m.point).z, {m.point, u}, {m.point, v}});
    }
    if (tracks.size() < 12)
      return;
    Pose pa = a.pose, pb = b.pose, pc = fit.pose;
    for (int pass = 0; pass < 2; pass++) {
      Matches ma = a.points, mb = b.points, mc = fit.inliers;
      for (auto &track : tracks) {
        double rho = 1 / track.depth;
        double sum = 0, weight = 0;
        auto observe = [&](Pose pose, Camera k, Pixel p) {
          V ray = k.ray(p);
          V d = cross(pose.q.inverse() * (pc.q * track.ray), ray);
          V t = cross(pose.local(pc.p), ray);
          sum -= dot(t, d);
          weight += dot(t, t);
        };
        observe(pa, a.image.k, track.first.pixel);
        observe(pb, b.image.k, track.second.pixel);
        // Reject inconsistent parallax and regularize poorly observed rays.
        if (weight < 1e-5 || std::abs(sum / weight - rho) > 0.12 * rho)
          continue;
        V point = pc.world(track.ray * ((weight + 0.01) / (sum + 0.01 * rho)));
        ma.push_back({point, track.first.pixel});
        mb.push_back({point, track.second.pixel});
        // Re-observe along the earlier ray instead of fitting a point
        // back to the very pixel from which it was constructed.
        V prior = pa.world(a.image.k.ray(track.first.pixel) * pa.local(point).z);
        mc.push_back({prior, frame.k.project(track.ray)});
      }
      if (!refine(pa, a.image.k, ma, 2, 2) || !refine(pb, b.image.k, mb, 2, 2) ||
          !refine(pc, frame.k, mc, 2, 2))
        return;
    }
    if (norm(pa.p - a.pose.p) < 0.02 && norm(pb.p - b.pose.p) < 0.02 &&
        norm(pc.p - fit.pose.p) < 0.02) {
      a.pose = pa;
      b.pose = pb;
      fit.pose = pc;
    }
  }

  double measure(Observation &now, float *out, int width, int height, double spinSigma,
                 double speedNoise = 0, double yawNoise = 0, const Image *raw = nullptr) {
    // Pick two independent baselines with overlapping fields of view.
    // Broad views have fewer frames with usable parallax. Spend the
    // dense search budget on each fresh exposure up to 10 Hz.
    // Do not spend the short moving interval waiting for the normal
    // 300 ms augmentation cycle. A fresh metric baseline may disappear
    // again on the next turn. Sampling more often never adds a landmark.
    bool moving = false;
    if (!raw) {
      for (auto it = history.rbegin(); it != history.rend() && now.time - it->time <= .5; ++it)
        if (norm(now.pose.p - it->pose.p) >= .03) {
          moving = true;
          break;
        }
    }
    const bool publish = now.time - lastDepth >= (raw ? 0.10 : moving ? .15 : 0.30) - 1e-9;
    const bool augment = !raw && now.time - lastTracks >= 0.30 - 1e-9;
    reason = publish ? shortBaseline : cadence;
    if (!publish && !augment)
      return 0;
    // Alternate working distances. A long baseline is useful for
    // distant ground, but the same motion can double the apparent
    // scale of a nearby wall and destroy patch correspondence.
    const bool field = raw != nullptr;
    const Image &texture = raw ? *raw : now.image;
    constexpr double baselines[] = {2.1, 0.5, 1.15};
    double limit = field ? baselines[attempts++ % 3] : 1.8;
    const Observation *far = nullptr, *near = nullptr;
    double baseline = 0, mid = 0;
    for (auto &ref : history) {
      double d = norm(ref.pose.p - now.pose.p);
      if (publish && d > .10 && d < limit)
        reason = noOverlap;
      if (d > 0.10 && d < limit && d > baseline &&
          norm((ref.pose.q.inverse() * now.pose.q).v) < 0.21) {
        baseline = d;
        far = &ref;
      }
    }
    if (!far)
      return 0;
    for (auto &ref : history) {
      double d = norm(ref.pose.p - now.pose.p);
      if (d > 0.05 && d < baseline * 0.78 && d > mid &&
          norm((ref.pose.q.inverse() * now.pose.q).v) < 0.18) {
        mid = d;
        near = &ref;
      }
    }
    if (publish)
      reason = noSecondView;
    if (!near)
      return 0;
    // Interleave depth sites across updates. Keep the output grid and
    // mark untested sites unknown. Bound cost on dense, close surfaces.
    int phase = nextPhase;
    if (field || augment)
      nextPhase = (nextPhase + 1) % 2;

    const Camera &k = now.image.k;
    int count = 0, tracked = 0, peaks = 0, consistent = 0;
    double variance = 0;
    // Two poses carry spin-scale error. Shared calibration bias cannot
    // be divided by the number of successful patch matches.
    const double common = 0.045 + std::sqrt(2.) * spinSigma;
    const double duration = now.time - far->time;
    const double translation = speedNoise * std::sqrt(0.1 * duration) / baseline;
    const double anglePixels = yawNoise * std::sqrt(duration) * k.fx;
    // A silhouette can support optical flow even when no voxel can
    // be cleared. Retry sparse maps on complementary pixels and fresh
    // exposures, without feeding extra points into pose refinement.
    for (int pass = 0; pass < 4; pass++) {
      // On a turning camera a long baseline can strongly foreshorten
      // a nearby surface. Retry a shorter pair with the same uniqueness
      // and sky tests on unfilled pixels only. This pass
      // never augments the tracker or changes the broad-view baselines.
      const bool extra = pass >= 2;
      if (pass == 2) {
        if (field || !publish || count >= 16 || mid <= .10)
          break;
        far = near;
        near = nullptr;
        double best = .05;
        for (auto &ref : history) {
          double d = norm(ref.pose.p - now.pose.p);
          if (d > best && d < mid * .78 && norm((ref.pose.q.inverse() * now.pose.q).v) < .18) {
            best = d;
            near = &ref;
          }
        }
        if (!near)
          break;
      }
      const bool addTracks = !extra && augment && tracked < 16;
      const bool depthOnly = !field && !addTracks;
      // On the shorter retry keep the original ten-pixel floor.
      // A close object can change scale too much on the long pair.
      const double pixelLimit = extra ? 1. / 10 : 1. / 14;
      if (depthOnly && (!publish || (extra && count >= 16)))
        break;
      for (int y = 0; y < height; y++)
        for (int x = (y + phase + pass) % 2; x < width; x += 2) {
          Pixel p = {(x + 0.5) * k.w / width - 0.5, (y + 0.5) * k.h / height - 0.5};
          // Spend the complementary pass on contrast close to the
          // measured ray. This can pick up a thin surface entirely
          // between the sites sampled on the first pass.
          if (depthOnly && localContrast(texture, p) < (pass == 1 && count >= 48 ? 32 : 20))
            continue;
          if ((extra && out[y * width + x] > 0) ||
              (depthOnly && !interior(texture, p, now.pose.q * k.ray(p), false)))
            continue;
          if (!surrounded(texture, p))
            continue;
          Patch patch(now.image, p);
          if (patch.energy < 3200)
            continue;
          V r = k.ray(p);
          Epipolar a(*far, now.pose, r), b(*near, now.pose, r);
          // Retain the original .86 integer score for pose tracks and
          // broad views. Only depth gets the additional candidates.
          // A fractional shift can depress the integer peak. Keep the
          // uniqueness test and verify the refined match in both views.
          double quality = 0;
          double rho = a.search(patch, quality);
          if (rho == 0 || (depthOnly && a.margin < Epipolar::depthMargin))
            continue;
          ++peaks;
          double sa = 0, sb = 0;
          double u = a.triangulate(patch, rho, sa, quality);
          if (u == 0 || sa > (depthOnly ? pixelLimit : .1))
            continue;
          double v = b.triangulate(patch, u, sb, quality);
          if (v == 0 || std::abs(v - u) > 0.1 * u)
            continue;
          double z = (sa * sa + sb * sb) / (u * sb * sb + v * sa * sa);
          // A common pose component remains even on agreement. Pixel error
          // projects into range in inverse proportion to parallax.
          double var = common * common + translation * translation +
                       (1 + anglePixels * anglePixels) * sa * sa +
                       0.25 * (v - u) * (v - u) / (u * u);
          if (field) {
            if (quality < .86 || var > 0.04)
              continue;
            // A silhouette can provide a repeatable 3D landmark but
            // cannot clear the ray through its centre. Keep these two
            // uses separate. Never publish such a point in the grid.
            now.points.push_back({now.pose.world(r * z), p});
          } else if (addTracks && quality >= .86 && tracked++ % 2 == 0) {
            // Preserve the optical observations for the sliding window
            // independently of whether they can clear a voxel.
            now.points.push_back({now.pose.world(r * z), p});
          }
          ++consistent;
          if (!publish || (!depthOnly && !interior(texture, p, now.pose.q * r, field)))
            continue;
          // Keep the two inverse depths within 5% even when a silhouette
          // supplies a good optical track. Failed sites stay unknown.
          if (!field && (a.margin < Epipolar::depthMargin || sa > pixelLimit ||
                         std::abs(v - u) > .05 * u || !a.supports(patch) || !b.supports(patch)))
            continue;
          variance += var;
          out[y * width + x] = float(z);
          count++;
        }
    }
    if (tracked >= 16)
      lastTracks = now.time;
    if (publish)
      reason = peaks < 16 ? noMatch : consistent < 16 ? uncertain : flatPatch;
    if (count < 16)
      return 0;
    reason = measured;
    // Keep the working baseline while it still resolves this surface.
    // A failed measurement advances to the next working distance.
    if (field)
      --attempts;
    lastDepth = now.time;
    return std::sqrt(variance / count);
  }
};
} // namespace vision
