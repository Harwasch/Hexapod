#pragma once
#include "Patch.hpp"
#include <deque>
#include <iterator>
#include <utility>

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

  // Compare the centre itself before relying on sparse support across
  // a high-contrast patch. A thin foreground may only span a few pixels.
  bool sameCentre(const Image &current, Pixel p) const {
    double sum = 0;
    for (int i = -1; i <= 1; ++i)
      for (int j = -1; j <= 1; ++j)
        sum += std::abs(image.sample(match.x + i, match.y + j) - current.sample(p.x + i, p.y + j));
    return sum <= 9 * 10;
  }

  bool returnsTo(const Image &current, Pixel p) const {
    Pixel q = p;
    return Patch(image, match).find(current, q, 3, .80) && q.squared(p) < 1;
  }

  static constexpr double nearLimit = 2.5;
  bool agrees(const Epipolar &other, const Image &current, Pixel p, const Patch &patch,
              double range, double difference, double quality, bool parallax) const {
    // A repeated pattern can round-trip to the same background patch.
    // Rescue a small margin only nearby, with two subpixel round trips.
    const bool unique = margin >= depthMargin;
    if (!unique && range > nearLimit)
      return false;
    if (difference > (range > 12 || (!parallax && range > nearLimit) ? .03 : .05))
      return false;
    const bool centre = sameCentre(current, p) && other.sameCentre(current, p);
    const double support = !centre && patch.energy >= 49 * 24 * 24 ? .90 : .78;
    if (!supports(patch, support) || !other.supports(patch, support))
      return false;
    if (!centre) {
      // Dense 7x7 support can expose a mismatch between the samples of
      // the original 13-pixel footprint. Keep both tests independent.
      Patch core(current, p, .5);
      if (!supports(core, .72, 1) || !other.supports(core, .72, 1))
        return false;
    }
    return (unique && parallax) ||
           (quality >= .86 && returnsTo(current, p) && other.returnsTo(current, p));
  }

  // At a silhouette a strong edge can carry the correlation even if
  // the pixel we would clear belongs to the other surface. Give samples
  // close to the centre luma more weight in both means and the NCC.
  bool supports(const Patch &patch, double minimum, int stride = 2) const {
    double sum = 0, sx = 0, sy = 0, xx = 0, xy = 0, yy = 0;
    for (int j = -3; j <= 3; ++j)
      for (int i = -3; i <= 3; ++i) {
        double x = patch.values[j + 3][i + 3];
        double y = image.sample(match.x + stride * i, match.y + stride * j);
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
    return xx > 0 && yy > 0 && xy > minimum * std::sqrt(xx * yy);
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

struct Window {
  // Optical depths with legacy match support but insufficient evidence
  // for a range. Mutually exclusive with the published numeric grid.
  std::vector<float> possible;
  const float *possibleData(int count) const {
    return count > 0 && possible.size() == size_t(count) ? possible.data() : nullptr;
  }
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
  // The last twelve tracking frames can all be at the same position.
  // Keep a bounded set of distinct, older views for depth only. Losing
  // tracking resets the entire Window including these references.
  std::deque<Observation> archive;
  void retire(Observation &old) {
    if (!archive.empty() && norm(archive.back().pose.p - old.pose.p) < .05 &&
        norm((old.pose.q.inverse() * archive.back().pose.q).v) < .08)
      return;
    if (archive.size() >= 16)
      archive.pop_front();
    archive.push_back({std::move(old.image), old.pose, {}, old.time});
  }

  static constexpr size_t trackingHistory = 12;
  void append(const Observation &view, size_t capacity = trackingHistory) {
    if (!history.empty() && view.time - history.back().time < 0.12)
      return;
    if (history.size() >= capacity) {
      if (capacity == trackingHistory)
        retire(history.front());
      history.pop_front();
    }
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

  // Repeated edges can triangulate a distant point in isolation even
  // with two baselines. Require another site within two grid steps at
  // a compatible optical depth. Symmetry makes removal order independent.
  static bool hasNeighbour(const float *z, int width, int height, int index) {
    int x = index % width, y = index / width;
    for (int j = std::max(0, y - 2); j <= std::min(height - 1, y + 2); ++j)
      for (int i = std::max(0, x - 2); i <= std::min(width - 1, x + 2); ++i) {
        int other = j * width + i;
        if (other != index && std::abs(z[other] - z[index]) < .10 * std::min(z[other], z[index]))
          return true;
      }
    return false;
  }

  // Predict parallax after compensating rotation. Include off-axis
  // directions since forward motion gives zero shift at the centre.
  static double parallax(const Observation &ref, const Observation &now, double distance) {
    const auto &k = ref.image.k;
    V translation = ref.pose.local(now.pose.p);
    Rotation rotation = ref.pose.q.inverse() * now.pose.q;
    double pixels = 0;
    for (V ray : {V{0, 0, 1}, V{.45, 0, 1}, V{-.45, 0, 1}, V{0, .25, 1}, V{0, -.25, 1}}) {
      V a = rotation * (ray * distance), b = a + translation;
      if (std::min(a.z, b.z) < .25 * distance)
        return 0;
      pixels += std::sqrt(k.project(a).squared(k.project(b)));
    }
    return pixels / 5;
  }

  // A locked pose does not bound the relative drift of two old views.
  // At the camera estimate's nominal 0.05 m/s velocity uncertainty,
  // two seconds of coherent drift could consume the entire 0.10 m
  // minimum primary baseline. Limit both references by exposure time,
  // even in a sparsely populated live window.
  static bool recent(const Observation &ref, const Observation &now) {
    const double age = now.time - ref.time;
    return age > 0 && age <= 2;
  }

  // Aim above the 14 and 7 pixel triangulation thresholds. Minimize
  // fractional error so an excessively wide baseline also loses.
  const Observation *reference(const Observation &now, double distance, double target, double floor,
                               double lo, double hi, double rotation) const {
    const Observation *best = nullptr;
    double error = 1e10;
    auto scan = [&](const auto &pool) {
      for (const auto &ref : pool) {
        double d = norm(ref.pose.p - now.pose.p);
        if (d <= lo || d >= hi || !recent(ref, now) ||
            norm((ref.pose.q.inverse() * now.pose.q).v) >= rotation)
          continue;
        double pixels = parallax(ref, now, distance);
        if (pixels < floor)
          continue;
        double e = std::abs(std::log(pixels / target));
        if (e < error) {
          best = &ref;
          error = e;
        }
      }
    };
    scan(history);
    scan(archive);
    return best;
  }

  double measure(Observation &now, float *out, int width, int height, double spinSigma,
                 double speedNoise = 0, double yawNoise = 0, const Image *raw = nullptr) {
    // Always give the live pair first refusal. Retry after two nominal
    // periods without a measurement. This still matches a new exposure
    // against two different baselines and never seeds pose refinement.
    possible.clear();
    double result = sample(now, out, width, height, spinSigma, speedNoise, yawNoise, raw, false);
    if (result > 0 || raw || reason == cadence || now.time - lastDepth < .60 || archive.empty())
      return result;
    // A failed search may already have written a partial grid.
    auto failure = reason;
    std::fill_n(out, width * height, 0);
    result = sample(now, out, width, height, spinSigma, speedNoise, yawNoise, raw, true);
    if (!result) {
      std::fill_n(out, width * height, 0);
      reason = failure;
    }
    return result;
  }

  double sample(Observation &now, float *out, int width, int height, double spinSigma,
                double speedNoise, double yawNoise, const Image *raw, bool retry) {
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
    const bool augment = !retry && !raw && now.time - lastTracks >= 0.30 - 1e-9;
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
    auto choose = [&](double lo, double hi, double rotation, double &best) {
      const Observation *view = nullptr;
      auto scan = [&](const auto &pool) {
        for (auto &ref : pool) {
          if (!recent(ref, now))
            continue;
          double d = norm(ref.pose.p - now.pose.p);
          if (publish && d > lo && d < hi)
            reason = noOverlap;
          if (d > lo && d < hi && d > best &&
              norm((ref.pose.q.inverse() * now.pose.q).v) < rotation) {
            view = &ref;
            best = d;
          }
        }
      };
      scan(history);
      if (retry)
        scan(archive);
      return view;
    };
    far = choose(.10, limit, .21, baseline);
    if (!far)
      return 0;
    near = choose(.05, baseline * .78, .18, mid);
    if (publish)
      reason = noSecondView;
    if (!near)
      return 0;
    // Keep the original order for landmarks. Depth tries both halves of
    // the grid even when the first half is rich in background texture.
    int phase = nextPhase;
    if (field || augment)
      nextPhase = (nextPhase + 1) % 2;

    const Camera &k = now.image.k;
    int count = 0, tracked = 0, peaks = 0, consistent = 0, strong = 0;
    // Count each strong correspondence once, including on the shorter
    // retry. This is evidence of picture quality, not a vote for air.
    std::vector<uint8_t> supported;
    if (!field && publish) {
      // A retry can corroborate a site, but a failed search must
      // preserve the warning already found in this same exposure.
      possible.resize(width * height);
      supported.resize(width * height);
    }
    std::vector<std::pair<int, double>> distant;
    double variance = 0;
    // Two poses carry spin-scale error. Shared calibration bias cannot
    // be divided by the number of successful patch matches.
    const double common = 0.045 + std::sqrt(2.) * spinSigma;
    const double duration = now.time - far->time;
    const double translation = speedNoise * std::sqrt(0.1 * duration) / baseline;
    const double anglePixels = yawNoise * std::sqrt(duration) * k.fx;
    // Two checkerboards per pair. Keep live tracks and near warnings
    // first. In a sparse picture, fill holes with pairs selected for
    // successively longer ranges. Never replace an accepted reading.
    constexpr double distances[] = {3, 6, 12, 24};
    const Observation *primary = far, *secondary = near;
    for (int pass = 0; pass < 4 + 2 * int(std::size(distances)); ++pass) {
      const bool extra = pass >= 2;
      const bool targeted = pass >= 4;
      if (extra && (field || !publish))
        break;
      if (pass == 2) {
        // Foreshortening may defeat the long pair on a nearby surface.
        far = secondary;
        near = nullptr;
        double best = .05;
        for (const auto &ref : history) {
          if (!recent(ref, now))
            continue;
          double d = norm(ref.pose.p - now.pose.p);
          if (d > best && d < mid * .78 && norm((ref.pose.q.inverse() * now.pose.q).v) < .18) {
            best = d;
            near = &ref;
          }
        }
        if (mid <= .10 || !near) {
          ++pass;
          continue;
        }
      }
      const double distance = targeted ? distances[(pass - 4) / 2] : 0;
      if (targeted) {
        if (count >= 64)
          break;
        if (pass % 2 == 0) {
          far = reference(now, distance, 20, 10, .10, 3, .21);
          near = far ? reference(now, distance, 13, 7, .05, .78 * norm(far->pose.p - now.pose.p), .18)
                     : nullptr;
          if (!near || (far == primary && near == secondary)) {
            ++pass;
            continue;
          }
        }
      }
      const bool addTracks = !extra && augment && tracked < 16;
      const bool depthOnly = !field && !addTracks;
      // On the shorter retry keep the original ten-pixel floor.
      // A close object can change scale too much on the long pair.
      const double pixelLimit = extra && !targeted ? 1. / 10 : 1. / 14;
      if (depthOnly && !publish)
        break;
      for (int y = 0; y < height; y++)
        for (int x = (y + phase + pass) % 2; x < width; x += 2) {
          Pixel p = {(x + 0.5) * k.w / width - 0.5, (y + 0.5) * k.h / height - 0.5};
          const int index = y * width + x;
          if ((extra && out[index] > 0) ||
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
          if (rho == 0)
            continue;
          ++peaks;
          double sa = 0, sb = 0;
          double u = a.triangulate(patch, rho, sa, quality);
          if (u == 0 || sa > .1)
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
          if (!field) {
            if (quality >= .86 && !supported[index]) {
              supported[index] = true;
              ++strong;
            }
            const double range = z * norm(r);
            // A longer search has more chances to find a false peak.
            // Require agreement at the centre and across the dense core.
            if (targeted) {
              if (range < .5 * distance || range > 2 * distance)
                continue;
              if (!a.sameCentre(now.image, p) || !b.sameCentre(now.image, p))
                continue;
              Patch core(now.image, p, .5);
              if (!a.supports(core, .80, 1) || !b.supports(core, .80, 1))
                continue;
            }
            const bool valid = a.agrees(b, now.image, p, patch, range, std::abs(v - u) / u, quality,
                                        sa <= pixelLimit);
            // A shorter pair cannot silently replace a nearer doubtful
            // return with a background surface. Keep one warning per site.
            if (!valid || (possible[index] > 0 && std::abs(possible[index] - z) > .1 * z)) {
              if (quality >= .86 && range <= Epipolar::nearLimit &&
                  (!possible[index] || z < possible[index]))
                possible[index] = float(z);
              continue;
            }
            possible[index] = 0;
            if (range > 4)
              distant.emplace_back(index, var);
          }
          variance += var;
          out[index] = float(z);
          count++;
        }
    }
    // Beyond four metres, reject isolated returns from any pair.
    // Keep the grid uncertainty over exactly the retained readings.
    for (const auto &[index, var] : distant)
      if (!hasNeighbour(out, width, height, index)) {
        // Keep the only evidence of a distant thin object off the range grid.
        possible[index] = out[index];
        out[index] = 0;
        variance -= var;
        --count;
      }
    if (tracked >= 16)
      lastTracks = now.time;
    if (publish)
      reason = peaks < 16 ? noMatch : consistent < 16 ? uncertain : flatPatch;
    // Preserve sparse pictures with enough independent supported sites.
    // A picture of only doubtful sites has no numeric uncertainty estimate.
    if (!count || (count < 16 && strong < 16))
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
