#pragma once
#include "Bundle.hpp"
#include "Motion.hpp"

namespace vision {
// A ray in the live view intersects the older camera at R*r + t*rho.
// Keep the measured pixel, not just the best depth bin: reprojection off
// the epipolar line is an independent check on the motion hypothesis.
struct RayMatch {
  Pixel pixel;
  double rho = 0, disparity = 0, residual = 0;
};

inline RayMatch trace(const Observation &view, Pose pose, V ray, const Patch &patch,
                      bool wide = false) {
  Epipolar ep(view, pose, ray);
  V d = ep.direction, t = ep.offset;
  auto &k = view.image.k;
  if (d.z < 0.45 || patch.energy < 2100)
    return {};
  Pixel origin = k.project(d);
  double pixels = norm(cross(d, t)) * k.fx / (d.z * d.z);
  // Keep the short-range sampler for nearby sites. Its coarse
  // inverse-depth step can skip six pixels at 30 cm. Use the
  // separate wide-baseline pass below for distant structure.
  double step = std::max(.06, 1.4 / std::max(pixels, 1.));
  double best = 0, second = 0;
  Pixel peak{};
  // For the sparse, longer baseline search use a one-pixel grid
  // across the first 112 pixels of disparity. Beyond this, the
  // regular short-baseline stereo is better conditioned.
  int budget = wide ? 112 : 70;
  if (wide)
    step = 1 / std::max(pixels, 1.);
  for (double inv = wide ? 3 * step : .025; inv < 3.3 && budget-- > 0; inv += step) {
    V q = d + t * inv;
    if (q.z < 0.4)
      continue;
    Pixel p = k.project(q);
    if (!k.inside(p, 12))
      continue;
    double score = patch.at(view.image, int(p.x + .5), int(p.y + .5));
    bool separate = p.squared(peak) > 16;
    if (score > best) {
      if (separate)
        second = best;
      peak = p;
      best = score;
    } else if (separate)
      second = std::max(second, score);
  }
  if (best < 0.63 || best - second < 0.05 || !patch.find(view.image, peak, 3, 0.82))
    return {};
  V r = k.ray(peak), a = cross(d, r), b = cross(t, r);
  double rho = -dot(a, b) / (dot(b, b) + 1e-12);
  double disparity = std::sqrt(peak.squared(origin));
  if (pixels < 1 || rho < 0.02 || rho > 3.5) {
    if (disparity > 2)
      return {};
    rho = 0;
  }
  V h = d + t * rho;
  if (h.z < 0.25)
    return {};
  double residual = k.project(h).squared(peak);
  if (residual > 4)
    return {};
  return {peak, rho, disparity, residual};
}

// Sample distributed features, favouring contrast on both axes. A
// large smooth region cannot borrow support from one busy foreground.
inline std::vector<Pixel> sites(const Image &frame, int columns = 24, int rows = 14) {
  std::vector<Pixel> points;
  int w = frame.k.w, h = frame.k.h;
  for (int j = 0; j < rows; j++)
    for (int i = 0; i < columns; i++) {
      Pixel best{};
      int maximum = 0;
      for (int y = std::max(10, j * h / rows + 2); y < std::min(h - 10, (j + 1) * h / rows); y += 4)
        for (int x = std::max(10, i * w / columns + 2); x < std::min(w - 10, (i + 1) * w / columns);
             x += 4) {
          auto p = frame.pixels.data() + w * y + x;
          int a = std::abs(p[-3] - p[3]) + std::abs(p[w * 3 - 3] - p[w * 3 + 3]);
          int b = std::abs(p[-3 * w] - p[3 * w]) + std::abs(p[3 - w * 3] - p[3 + w * 3]);
          int score = std::min(a, b) * 3 + std::max(a, b);
          if (score > maximum) {
            maximum = score;
            best = {double(x), double(y)};
          }
        }
      if (maximum >= 65)
        points.push_back(best);
    }
  return points;
}

struct Link {
  Observation view;
  double length;
  double variance;
  Thumbnail small{view.image};
};

struct Chain {
  DTAudit audit{};
  std::deque<Link> map;
  // Keep original phone points with the appearance they had in the
  // aircraft camera. They must survive eviction and graph deformation.
  std::deque<Link> controls;
  double lastControl = -1e10, candidate = -1e10, candidateKey = -1e10;
  V correction{};
  Rotation rotation{};
  bool pendingControl(double time) const { return time > candidate && time - candidate <= .35; }
  std::deque<Observation> recent;
  double length = 0, root = 0, variance = 0;
  V scaleDrift{};
  // A nuisance component shared by the entire unanchored stretch.
  // Local matches can constrain motion relative to it but cannot
  // observe it. Even a return to a local key must retain this floor.
  double commonVariance = 0, gainDistance = 0, sinceSpin = 0;
  double scaleNoise = .03;
  // A new, better measured chord changes only subsequent increments.
  // The gain error already accumulated on this leg remains correlated.
  double slope(double calibrated) const {
    return std::max(scaleNoise, .03 * std::exp(-calibrated));
  }
  double growth(double d, double calibrated) const {
    double increment = d * slope(calibrated);
    return .00012 * d + increment * (2 * gainDistance + increment);
  }
  void commit(double time, double sigma, bool anchored) {
    if (anchored) {
      sinceSpin = gainDistance = commonVariance = 0;
      scaleNoise = .03;
    }
    commonVariance = std::max(commonVariance, sigma * sigma);
    if (!recent.empty() && recent.back().time == time)
      for (auto &m : recent.back().points)
        m.poseSigma = std::max(m.poseSigma, sigma);
    if (anchored && sigma < .10 && !recent.empty() && recent.back().time == time &&
        recent.back().points.size() >= 32) {
      const auto &view = recent.back();
      bool duplicate = false;
      double floor = sigma;
      for (auto &key : controls)
        if (norm(key.view.pose.p - view.pose.p) < .18 &&
            norm((key.view.pose.q.inverse() * view.pose.q).v) < .10)
          duplicate = true;
      for (auto &m : view.points)
        floor = std::max(floor, m.poseSigma);
      if (!duplicate && floor < .10) {
        if (controls.size() == 32)
          controls.pop_front();
        controls.push_back({view, length, floor * floor});
      }
    }
    if (!map.empty() && map.back().view.time == time) {
      auto &key = map.back();
      key.variance = std::max(key.variance, commonVariance);
      for (auto &m : key.view.points)
        m.poseSigma = std::max(m.poseSigma, sigma);
    }
  }
  double unsupported = 0;
  bool connected = false;
  int loops = 0;
  double lastLoop = -1e10;
  double lastVisual = -1e10;
  bool bridge(double time) const { return time - lastVisual <= .5; }

  // Spread the new end-point constraint through the unfixed path,
  // weighting each link by distance from its preceding fixed node.
  void close(Pose predicted, Pose registered, double fixedLength, double fixedVariance) {
    V correction = registered.p - predicted.p;
    Rotation dq = registered.q * predicted.q.inverse();
    if (dq.w < 0)
      dq = {dq.v * (-1), -dq.w};
    if (norm(correction) >= .35 || norm(dq.v) >= .08) {
      map.clear();
      recent.clear();
    } else if (length - fixedLength > 0.5) {
      for (auto &key : map) {
        if (key.length <= fixedLength)
          continue;
        double f = std::min(1., (key.length - fixedLength) / (length - fixedLength));
        Rotation q = Rotation{dq.v * f, 1 + (dq.w - 1) * f} * Rotation{};
        auto &v = key.view;
        V target = v.pose.p + correction * f;
        for (auto &m : v.points)
          m.point = target + q * (m.point - v.pose.p);
        v.pose.q = q * v.pose.q;
        v.pose.p = target;
        // The correction changes the mean, not the capture-time floor.
        key.variance = std::max(key.variance, fixedVariance * f * f);
      }
      loops++;
    }
    root = length;
    variance = fixedVariance;
    scaleDrift = {};
    unsupported = 0;
    connected = true;
  }

  void step(V delta, double calibrated) {
    double d = norm(delta);
    commonVariance += growth(d, calibrated);
    gainDistance += d * slope(calibrated);
    sinceSpin += d;
    // Shared scale error grows linearly. It cannot be divided down
    // by the number of observed rays. Use a wider prior while metric
    // chords are too short to estimate the speed calibration.
    // A common velocity gain acts on the displacement vector. When
    // reversing it cancels, while independent noise grows on both legs.
    scaleDrift = scaleDrift + delta * slope(calibrated);
    length += d;
    // Independent short-baseline triangulation noise is accumulated in
    // variance. Shared scale/heading error is added separately below.
    variance += 0.00012 * d;
  }

  double sigma() const {
    return std::sqrt(variance + dot(scaleDrift, scaleDrift) + unsupported * unsupported);
  }

  void append(const Observation &view, const Matches &landmarks, double error = 0,
              bool trusted = false) {
    if (!connected)
      return;
    if (!recent.empty() && view.time - recent.back().time > 0.26)
      recent.clear();
    if (recent.size() >= 8) {
      audit.evicted += int(recent.front().points.size());
      recent.pop_front();
    }
    Matches retained;
    size_t n = std::min<size_t>(landmarks.size(), 180);
    retained.reserve(n);
    for (size_t i = 0; i < n; i++)
      retained.push_back(landmarks[i * landmarks.size() / n]);
    recent.push_back({view.image, view.pose, std::move(retained), view.time});
    // A weak estimate may supply image correspondences, but it must
    // never return later as an independent loop constraint. Carry the
    // total pose uncertainty, including past registration disagreement.
    if (!trusted || landmarks.size() < 18 ||
        (!map.empty() && length - map.back().length < 0.24 &&
         norm((map.back().view.pose.q.inverse() * view.pose.q).v) < .14))
      return;
    if (map.size() >= 96)
      map.pop_front();
    for (auto &m : recent.back().points)
      error = std::max(error, m.poseSigma);
    map.push_back({recent.back(), length, error * error});
  }

  // Revisit a view only with geometric support from previously
  // triangulated points, independently of the new image pair.
  Fit revisit(const Image &frame, Pose guess, double time) {
    // Relative keys constrain the deformation only. A control has an
    // unbroken association to original surveyed points. Require the same
    // correction in two different, non-frozen exposures. Never retire the
    // inherited error here: the caller must still accept the capture.
    if (commonVariance >= .01 && (pendingControl(time) || time - lastControl >= .25)) {
      const Link *key = nullptr;
      double score = .85;
      for (const auto &k : controls) {
        if (time - k.view.time < 1 || k.variance >= commonVariance)
          continue;
        auto &v = k.view;
        double d = norm(v.pose.p - guess.p) + 3 * norm((v.pose.q.inverse() * guess.q).v);
        if (d < score) {
          score = d;
          key = &k;
        }
      }
      if (key) {
        audit.controlSearch++;
        lastControl = time;
        const auto &v = key->view;
        auto points = follow(v.image, v.pose, v.points, frame, guess, 9, .85);
        auto fit = consensus(frame.k, points, guess, false);
        V shift = fit.pose.p - guess.p;
        Rotation dq = fit.pose.q * guess.q.inverse();
        if (fit.cells >= 6 && fit.count() >= 32 && 4 * fit.count() >= 3 * int(points.size()) &&
            fit.rms <= 1.25 && norm(shift) <= .11 && norm(dq.v) <= .035) {
          bool verified = pendingControl(time) && candidateKey == v.time &&
                          norm(shift - correction) < .035 &&
                          norm((dq * rotation.inverse()).v) < .01;
          candidateKey = v.time;
          candidate = time;
          correction = shift;
          rotation = dq;
          if (verified) {
            candidate = -1e10;
            fit.surveyed = std::sqrt(key->variance);
            return fit;
          }
          return {};
        }
        candidate = -1e10;
      }
    }
    if (time - lastLoop < 0.45)
      return {};
    const Link *near = nullptr;
    double best = 1;
    for (auto &key : map) {
      auto &v = key.view;
      // An out-and-back can revisit an earlier local key without a
      // video gap. Require an actual detour, not successive frames.
      double d = norm(v.pose.p - guess.p);
      bool returned =
          time - v.time > 2 && d < .22 && length - key.length > .6 && length - key.length > 4 * d;
      if (time - v.time < 1 || (key.length >= root && bridge(time) && !returned) ||
          key.variance > std::max(.003, commonVariance))
        continue;
      double score = norm(v.pose.p - guess.p) + 3 * norm((v.pose.q.inverse() * guess.q).v);
      if (score < best) {
        near = &key;
        best = score;
      }
    }
    if (!near)
      return {};
    audit.localSearch++;
    lastLoop = time;
    auto &v = near->view;
    auto m = follow(v.image, v.pose, v.points, frame, guess, 9, 0.85);
    auto fit = consensus(frame.k, m, guess, false);
    if (fit.cells < 6 || fit.count() < 25 || fit.count() * 4 < 3 * int(m.size()) ||
        fit.rms > 1.25 || norm(fit.pose.p - guess.p) > 0.11 ||
        norm((fit.pose.q.inverse() * guess.q).v) > 0.035)
      return {};
    commonVariance = std::max(commonVariance, near->variance);
    if (bridge(time) && near->length >= root && fit.rms > 1)
      return {};
    close(guess, fit.pose, std::max(root, near->length), near->variance + 0.0004);
    return fit;
  }
};

// Grow the map before a doorway or yaw takes the last control out of
// view. The nearest temporal neighbour may have almost no translation.
// Search two earlier, independently accepted *keyframes* instead.
inline int seedFrontier(Chain &c, Observation &live) {
  if (live.points.size() >= 120 || c.map.size() < 3)
    return 0;
  const Link *base = nullptr, *middle = nullptr;
  double longest = .24;
  int budget = 18;
  for (auto it = c.map.rbegin(); it != c.map.rend() && budget-- > 0; ++it) {
    auto &v = it->view;
    double d = norm(v.pose.p - live.pose.p);
    if (v.time < live.time && d > longest && d < 1.4 &&
        norm((v.pose.q.inverse() * live.pose.q).v) < .22) {
      base = &*it;
      longest = d;
    }
  }
  if (!base)
    return 0;
  double best = .25 * longest;
  budget = 18;
  for (auto it = c.map.rbegin(); it != c.map.rend() && budget-- > 0; ++it) {
    auto &v = it->view;
    double d = norm(v.pose.p - live.pose.p);
    double score = std::abs(d - .56 * longest);
    if (v.time != base->view.time && v.time < live.time && score < best &&
        norm((v.pose.q.inverse() * live.pose.q).v) < .18) {
      middle = &*it;
      best = score;
    }
  }
  if (!middle)
    return 0;
  const auto &k = live.image.k;
  double floor = std::sqrt(std::max({base->variance, middle->variance, c.commonVariance}));
  int added = 0;
  for (auto p : sites(live.image, 18, 10)) {
    if (live.points.size() >= 180 || added >= 64)
      break;
    if (std::any_of(live.points.begin(), live.points.end(),
                    [p](const Match &m) { return p.squared(m.pixel) < 36; }))
      continue;
    V ray = k.ray(p);
    Patch patch(live.image, p);
    auto b = trace(base->view, live.pose, ray, patch, true);
    if (b.disparity < 6 || b.rho <= 0)
      continue;
    // Verify a second observation by an independent epipolar search,
    // never by copying depth from the first peak.
    auto a = trace(middle->view, live.pose, ray, patch, true);
    if (a.disparity < 2.5 || a.rho <= 0 || std::abs(a.rho - b.rho) > .18 * b.rho)
      continue;
    double wa = a.disparity * a.disparity, wb = b.disparity * b.disparity;
    double inv = (a.rho * wa + b.rho * wb) / (wa + wb);
    V point = live.pose.world(ray * (1 / inv));
    auto matches = [&](const Observation &v, Pixel pixel) {
      V q = v.pose.local(point);
      return q.z > .2 && v.image.k.project(q).squared(pixel) <= 2.25;
    };
    if (!matches(base->view, b.pixel) || !matches(middle->view, a.pixel))
      continue;
    live.points.push_back(
        {point, p, floor, std::hypot(1 / b.disparity, std::sqrt(.0002) / longest), live.time});
    ++added;
  }
  return added;
}

inline Pose interpolate(Pose a, Pose b, double f) {
  Rotation delta = a.q.inverse() * b.q;
  if (delta.w < 0)
    delta = {delta.v * (-1), -delta.w};
  a.q = a.q * Rotation{delta.v * f, 1 + f * (delta.w - 1)};
  a.p = a.p + (b.p - a.p) * f;
  return a;
}

// Decoder arrival intervals can differ from the time between exposures.
// Score small changes of the exposure interval on a subset of static rays
// before correlating the full image. The correction stays local to this view.
inline Pose exposure(const Observation &old, const Image &frame, Pose pose,
                     const std::vector<Pixel> &grid) {
  if (grid.size() < 24)
    return pose;
  double angle = norm((old.pose.q.inverse() * pose.q).v);
  if (angle < .005)
    return pose;
  Pose winner = pose;
  double best = 0;
  for (double factor : {1., .8, 1.2, .6, 1.4}) {
    Pose candidate = interpolate(old.pose, pose, factor);
    double sum = 0;
    for (size_t i = 0; i < grid.size(); i += 7) {
      auto p = grid[i];
      Patch patch(frame, p);
      if (patch.energy < 2100)
        continue;
      Epipolar e(old, candidate, frame.k.ray(p));
      double score = 0;
      for (double rho : {.15, .3, .5, .75, 1., 1.35, 1.8, 2.5}) {
        V x = e.direction + e.offset * rho;
        if (x.z < 0.35)
          continue;
        Pixel projected = old.image.k.project(x);
        if (old.image.k.inside(projected, 7))
          score =
              std::max(score, patch.at(old.image, int(projected.x + .5), int(projected.y + .5)));
      }
      sum += std::max(0., score - .6);
    }
    if (sum > best) {
      winner = candidate;
      best = sum;
    }
  }
  return winner;
}

inline Image reduced(const Image &src) {
  Image dst = src;
  int w = src.k.w;
  auto &k = dst.k;
  k.w /= 2;
  k.h /= 2;
  k.fx /= 2;
  k.fy /= 2;
  k.cx = (k.cx - .5) * .5;
  k.cy = (k.cy - .5) * .5;
  dst.pixels.resize(k.w * k.h);
  for (int j = 0; j < k.h; ++j)
    for (int i = 0; i < k.w; ++i) {
      auto p = src.pixels.data() + 2 * (j * w + i);
      dst.pixels[j * k.w + i] = (p[0] + p[1] + p[w] + p[w + 1] + 2) / 4;
    }
  return dst;
}

// Fit a single six-axis pose over previously measured points. Score
// each live feature once even when it survived in several keyframes.
// New stereo points from the current exposure cannot vote in this fit.
inline Fit resect(const Chain &chain, const Image &frame, Pose seed) {
  Matches matches;
  bool occupied[48 * 27] = {};
  auto add = [&](const Matches &rays) {
    for (auto &ray : rays) {
      int x = int(ray.pixel.x * 48 / frame.k.w);
      int y = int(ray.pixel.y * 27 / frame.k.h);
      if (x < 0 || x >= 48 || y < 0 || y >= 27 || occupied[y * 48 + x])
        continue;
      matches.push_back(ray);
      occupied[y * 48 + x] = true;
    }
  };
  const Observation *primary = nullptr;
  int budget = 3;
  for (auto it = chain.recent.rbegin(); it != chain.recent.rend() && budget; ++it) {
    if (it->points.empty() || norm((it->pose.q.inverse() * seed.q).v) > .25)
      continue;
    if (!primary)
      primary = &*it;
    else if (primary->time - it->time < .15)
      continue;
    add(follow(it->image, it->pose, it->points, frame, seed, 6, .80));
    --budget;
    if (matches.size() >= 145)
      break;
  }
  if (!primary)
    return {};
  // A biased velocity, an old gimbal report or a fast pan can put
  // correct bearings outside the full-size patch search.
  if (matches.size() < 28 && frame.k.w >= 240 && primary->image.k.w >= 240) {
    auto coarse = primary->points;
    for (auto &m : coarse)
      m.pixel = {(m.pixel.x - .5) * .5, (m.pixel.y - .5) * .5};
    auto small = reduced(frame);
    auto rays = follow(reduced(primary->image), primary->pose, coarse, small, seed, 10, .82);
    auto fit = consensus(small.k, rays, seed, false);
    if (fit.count() >= 15 && fit.cells >= 4 && norm(fit.pose.p - seed.p) < .10 &&
        norm((seed.q.inverse() * fit.pose.q).v) < .045) {
      add(follow(primary->image, primary->pose, primary->points, frame, fit.pose, 4, .80));
      seed = fit.pose;
    }
  }
  auto measured = consensus(frame.k, matches, seed, false);
  // Reproject and trim drifting points before the next frame. Keep
  // the original candidate count for the inlier fraction check.
  if (measured.rms > 1 && measured.count() >= 24) {
    Matches stable;
    for (const auto &m : measured.inliers) {
      V p = measured.pose.local(m.point);
      if (p.z > .2 && frame.k.project(p).squared(m.pixel) <= 4)
        stable.push_back(m);
    }
    auto polished = consensus(frame.k, stable, measured.pose, false);
    if (polished.count() >= 15 && polished.cells >= 4 &&
        polished.count() * 2 >= int(matches.size()) && polished.rms < measured.rms)
      measured = std::move(polished);
  }
  if (measured.count() < 15 || measured.cells < 4 || measured.count() * 2 < int(matches.size()) ||
      measured.rms > 1.5)
    return {};
  return measured;
}

struct Local {
  DTAudit audit{};
  Fit fit;
  Matches landmarks;
  int metric = 0;
  double scale = 0;
  bool partial = false;
  double portion = 0;
};

inline Local extend(const Chain &chain, const Image &frame, Pose prediction, double time,
                    bool rate) {
  if (!chain.connected || chain.recent.empty() || !chain.bridge(time))
    return {};
  const auto &last = chain.recent.back();
  if (time - last.time > 0.24)
    return {};
  auto grid = sites(frame);
  // A close doorway can leave just a narrow strip of wall in view.
  // Spend unused patch slots on a finer, still spatially distributed
  // sample, without increasing work on fully textured pictures.
  if (grid.size() < 130) {
    auto fine = sites(frame, 36, 21);
    if (fine.size() > grid.size() && fine.size() <= 336)
      grid = std::move(fine);
  }
  Pose pose = exposure(last, frame, prediction, grid);
  // Reproject the previous submap first. Unlike pairwise flow, these
  // points have a metric depth determined before this frame arrived.
  auto measured = resect(chain, frame, pose);
  // Only older, independently verified depths enter pose optimization.
  // Prefer the long chord when it still spans the image and agrees
  // with the fit to all points. A few precise points in one corner
  // cannot certify the scale for the rest of the image.
  if (measured.count() >= 32) {
    Matches strong;
    for (const auto &m : measured.inliers)
      if (m.scaleSigma == 0 || (m.chord >= .45 && m.scaleSigma <= .055))
        strong.push_back(m);
    const int refined =
        std::count_if(strong.begin(), strong.end(), [](const Match &m) { return m.chord >= .45; });
    if (refined >= 24 && strong.size() >= 32 && strong.size() < measured.inliers.size()) {
      auto alt = consensus(frame.k, strong, measured.pose, false);
      if (alt.count() >= 32 && alt.cells >= 6 && alt.rms <= 1.25 &&
          alt.count() * 4 >= int(strong.size()) * 3 && norm(alt.pose.p - measured.pose.p) < .025 &&
          norm((alt.pose.q.inverse() * measured.pose.q).v) < .008)
        measured = std::move(alt);
    }
  }
  if (rate && measured.count() >= 15) {
    auto joint = consensus(frame.k, measured.inliers, pose, false, &prediction);
    if (joint.cells >= 4 && joint.count() * 4 >= 3 * measured.count() && joint.rms <= 1.5)
      measured = std::move(joint);
  }
  Local result;
  if (measured.count() >= 15 && measured.cells >= 4 && norm(measured.pose.p - pose.p) < 0.07 &&
      norm((measured.pose.q.inverse() * pose.q).v) < 0.035) {
    result.metric = measured.count();
    for (const auto &m : measured.inliers)
      result.scale += m.scaleSigma * m.scaleSigma;
    result.scale = std::sqrt(result.scale / result.metric);
    // In a turn, a one-pixel angular error trades directly against
    // several centimetres of apparent translation. Apply a local rate
    // prior only inside its measured innovation gate. Do not update a
    // point or a pose unless independent metric geometry was present.
    pose = measured.pose;
    result.fit = std::move(measured);
    result.fit.rms = result.fit.rms * result.fit.rms * result.metric;
  }

  const Observation *base = nullptr;
  for (auto &v : chain.recent) {
    if (&v == &last)
      break;
    double d = norm(v.pose.p - pose.p);
    if (!v.points.empty() && d > .065 && d < .36 && norm((v.pose.q.inverse() * pose.q).v) < .30) {
      base = &v;
      break;
    }
  }
  // Forward flight gives little disparity in a single frame. Test
  // the same point at a second, intermediate keyframe as well.
  const Observation *mid = nullptr;
  if (base) {
    double full = norm(base->pose.p - pose.p);
    for (auto &v : chain.recent) {
      double d = norm(v.pose.p - pose.p);
      if (!v.points.empty() && d > full * .4 && d < full * .75 && &v != &last &&
          norm((v.pose.q.inverse() * pose.q).v) < .20) {
        mid = &v;
        break;
      }
    }
  }
  auto &audit = result.audit;
  if (base)
    audit.baseline = norm(base->pose.p - pose.p);
  for (auto &m : result.fit.inliers)
    audit.surviving += m.birth >= 0;
  auto &fit = result.fit;
  fit.pose = pose;
  bool occupied[12] = {};
  Matches historical;
  int checked = 0, valid = 0, confirmed = 0;
  double yawSum = 0, weight = 0, residual = 0;
  for (auto p : grid) {
    V ray = frame.k.ray(p);
    Patch patch(frame, p);
    if (patch.energy < 2100)
      continue;
    checked++;
    RayMatch a = trace(last, pose, ray, patch);
    if (a.pixel.x == 0)
      continue;
    valid++;
    residual += a.residual;
    V d = last.pose.q.inverse() * (pose.q * ray), t = last.pose.local(pose.p);
    V normal = cross(last.image.k.ray(a.pixel), t);
    double slope = dot(normal, cross({0, 1, 0}, d));
    yawSum += slope * dot(normal, d);
    weight += slope * slope;
    int cell = int(4 * p.x / frame.k.w) + 4 * int(3 * p.y / frame.k.h);
    occupied[cell] = true;
    // A second independent baseline must confirm depth before a
    // correspondence can enter the map. Bearing-only tracks constrain
    // rotation but are never reported as 3D points.
    if (!base && chain.recent.size() > 1) {
      const auto &older = chain.recent[chain.recent.size() - 2];
      if (norm((older.pose.q.inverse() * pose.q).v) < 0.17 &&
          trace(older, pose, ray, patch).pixel.x > 0)
        confirmed++;
    }
    if (!base)
      continue;
    // Keep the fine, wide-baseline search for steeper views. At a
    // grazing angle, repeated ground texture can reproduce a false
    // near peak across several cameras on the same shallow chord.
    bool grazing = (pose.q * V{0, 0, 1}).y > .35 && result.metric < 100 && audit.baseline > .12;
    auto b = trace(*base, pose, ray, patch, grazing);
    if (!b.pixel.x && a.rho > 0 && a.disparity >= 3) {
      Epipolar ep(*base, pose, ray);
      // A fast forward step changes the projected footprint in
      // the older view. Predict magnification from the first baseline.
      V h = ep.direction + ep.offset * a.rho;
      if (h.z > .65 && h.z < 1.5) {
        Patch scaled(frame, p, h.z);
        Pixel measuredPixel = base->image.k.project(h);
        if (scaled.find(base->image, measuredPixel, 5, .86)) {
          V r = base->image.k.ray(measuredPixel);
          V u = cross(ep.direction, r), v = cross(ep.offset, r);
          double inv = -dot(u, v) / (dot(v, v) + 1e-12);
          V q = ep.direction + ep.offset * inv;
          if (inv > .02 && inv < 3 && q.z > .25 && ep.direction.z > .35 &&
              base->image.k.project(q).squared(measuredPixel) < 1.5)
            b = {measuredPixel, inv,
                 std::sqrt(base->image.k.project(ep.direction).squared(measuredPixel)), 0};
        }
      }
    }
    if (b.pixel.x && (b.disparity < 3 || a.disparity < 3 || std::abs(a.rho - b.rho) < .3 * b.rho))
      confirmed++;
    else if (chain.recent.size() > 2 && b.pixel.x == 0) {
      const auto &older = chain.recent[chain.recent.size() - 2];
      if (&older != base && norm((older.pose.q.inverse() * pose.q).v) < .17 &&
          trace(older, pose, ray, patch).pixel.x > 0)
        confirmed++;
    }
    // Triangulate from two older camera centres. The current
    // measurement is excluded from both rays. This third-view test
    // survives loss of the original point detector in a sharp turn.
    if (!result.metric && !last.points.empty() && b.pixel.x &&
        norm(base->pose.p - last.pose.p) > .05) {
      V r0 = base->image.k.ray(b.pixel), r1 = last.image.k.ray(a.pixel);
      V direction = last.pose.q.inverse() * (base->pose.q * r0);
      V offset = last.pose.local(base->pose.p);
      V u = cross(direction, r1), v = cross(offset, r1);
      double inv = -dot(u, v) / (dot(v, v) + 1e-12);
      if (inv > .02 && inv < 3.5 && direction.z > .35) {
        auto point = base->pose.world(r0 * (1 / inv));
        auto local = last.pose.local(point);
        double parallax = std::sqrt(last.image.k.project(direction).squared(a.pixel));
        if (local.z > .2 && parallax >= 6 && last.image.k.project(local).squared(a.pixel) < 1.5)
          historical.push_back(
              {point, p, std::sqrt(chain.commonVariance),
               std::hypot(1 / parallax, std::sqrt(.0002) / norm(base->pose.p - last.pose.p))});
      }
    }
    if (mid && b.disparity >= 6 && a.disparity < .4 * b.disparity)
      a = trace(*mid, pose, ray, patch);
    if (!b.pixel.x || !a.pixel.x) {
      audit.failed++;
      continue;
    }
    if (a.rho == 0 || a.disparity < 2.5 || b.rho == 0 || b.disparity < 6) {
      audit.parallax++;
      continue;
    }
    if (std::abs(a.rho - b.rho) > .18 * b.rho) {
      audit.disagree++;
      continue;
    }
    double rho = (a.rho * a.disparity + b.rho * b.disparity) / (a.disparity + b.disparity);
    V point = pose.world(ray * (1 / rho));
    V prior = base->pose.world(base->image.k.ray(b.pixel) * base->pose.local(point).z);
    V r = pose.local(prior);
    if (r.z < .20 || frame.k.project(r).squared(p) > 4)
      continue;

    fit.rms += frame.k.project(r).squared(p);
    // A stereo point inherits the worse endpoint. Never treat a
    // re-observation of this stretch as independent scale evidence.
    // One pixel of correspondence error, plus the differential
    // baseline error of two endpoints (10 mm each). Preserve it as
    // common scale uncertainty when this cohort carries the camera.
    double length = norm(base->pose.p - pose.p);
    double scale = std::hypot(1. / b.disparity, std::sqrt(.0002) / length);
    const double floor = std::sqrt(chain.commonVariance);
    fit.inliers.push_back({prior, p, floor, scale, time});
    result.landmarks.push_back({point, p, floor, scale, time});
    audit.made++;
  }
  int cells = 0;
  for (bool x : occupied)
    cells += x;
  double yaw = -yawSum / (weight + 1e-6);
  audit.paired = valid;
  audit.tried = checked;
  result.portion = double(valid) / std::max(1, checked);
  // A doorway can clip the good region to a strip. Retain temporal
  // continuity only on independently confirmed correspondences. A strip
  // cannot solve a six-axis pose and never grants lock or enters the map.
  result.partial = confirmed >= 18 && cells >= 3 && valid * 4 >= checked &&
                   residual < valid * 1.25 && std::abs(yaw) < .02;
  // When yaw takes the old baseline out of view, an especially well
  // supported pair can preserve the image sequence until the next
  // baseline. It cannot add points, supply a pose or clear a voxel.
  if (valid >= 55 && cells >= 6 && valid * 3 >= checked && residual < valid && std::abs(yaw) < .012)
    result.partial = true;
  if (confirmed >= 12 && valid >= 22 && cells >= 5 && valid * 4 >= checked &&
      std::abs(yaw) < 0.02) {
    if (!result.metric)
      fit.pose.q = Rotation{{0, yaw * .5, 0}, 1} * fit.pose.q;
    fit.cells = std::max(cells, fit.cells);
    fit.bearings = valid;
    fit.rms += residual;
  }
  if (!result.metric && historical.size() >= 22 && result.partial) {
    auto check = consensus(frame.k, historical, pose, false, rate ? &prediction : nullptr);
    if (check.count() >= 18 && check.count() * 4 >= 3 * int(historical.size()) &&
        check.cells >= 5 && check.rms < 1.25 && norm(check.pose.p - pose.p) < .045 &&
        norm((check.pose.q.inverse() * pose.q).v) < .012) {
      result.metric = check.count();
      for (auto &m : check.inliers)
        result.scale += m.scaleSigma * m.scaleSigma;
      result.scale = std::sqrt(result.scale / result.metric);
      check.pose = interpolate(pose, check.pose, rate ? .3 : 1.);
      check.bearings = fit.bearings;
      check.rms = check.rms * check.rms * check.count() + residual;
      fit = std::move(check);
    }
  }
  // Preserve long-lived ranges instead of retriangulating the entire
  // map through each new short, correlated baseline. Reserve at least
  // one third of the slots for points entering at the edges.
  Matches keep;
  int older = std::min(120, result.metric);
  for (int i = 0; i < older; ++i)
    keep.push_back(fit.inliers[i * result.metric / older]);
  size_t fresh = std::min<size_t>(180 - older, result.landmarks.size());
  for (size_t i = 0; i < fresh; ++i)
    keep.push_back(result.landmarks[i * result.landmarks.size() / fresh]);
  result.landmarks = std::move(keep);
  fit.rms = std::sqrt(fit.rms / std::max(1, fit.count() + fit.bearings));
  return result;
}
} // namespace vision
