#pragma once
#include "Chain.hpp"

namespace vision {
// Phone poses are measured, not optimized from the aircraft pictures.
// Estimate inverse range along a unit world ray. At infinity the epipolar
// search has a perfectly good endpoint, but translation is unobservable.
struct Survey {
  struct Point {
    Pixel pixel;
    V ray;
    double range, relative;
  };
  struct Key {
    Image image;
    Pose pose;
    double time, bound;
    std::vector<Pixel> missing;
    std::vector<Point> points;
  };
  std::vector<Key> keys;
  DTSurvey stats{};
  bool ready = false;
  double bound = 0;
  void add(const Image &image, Pose pose, Camera depthLens, const float *depth, double time,
           double error) {
    if (!(error >= 0 && error <= .05 && std::isfinite(time)) || keys.size() >= 72 ||
        std::abs((pose.q * V{0, 0, 1}).y) > .6 || image.periodic())
      return;
    Key key{image, pose, time, error};
    for (auto u : sites(image, 32, 18)) {
      auto p = depthLens.project(image.k.ray(u));
      if (!depthLens.inside(p, 1))
        continue;
      float d = depth[int(p.y + .5) * depthLens.w + int(p.x + .5)];
      if (d == 0 && Patch(image, u).energy >= 2100)
        key.missing.push_back(u);
    }
    if (key.missing.size() >= 12)
      keys.push_back(std::move(key));
  }

  // Pose uncertainty is shared by all pixels in one view. Use both
  // position bounds plus a time-dependent angular drift allowance.
  static double uncertainty(double range, double sine, double baselineSigma, double pixelAngle,
                            double angularDrift) {
    if (!(sine > 0 && range > 0))
      return 1e9;
    return (baselineSigma / range + pixelAngle + angularDrift) / sine;
  }

  static std::optional<Point> triangulate(const Key &a, const Key &b, Pixel u) {
    auto &k = b.image.k;
    V ray = a.pose.q * a.image.k.ray(u);
    ray = ray * (1 / norm(ray));
    V r = b.pose.q.inverse() * ray, t = b.pose.local(a.pose.p);
    if (r.z < .5)
      return {};
    double transverse = norm(cross(r, t));
    if (transverse < .08)
      return {};
    Patch patch(a.image, u, a.image.k.fx / k.fx);
    if (patch.energy < 1600)
      return {};
    Pixel peak{};
    double best = 0, second = 0;
    // Stop at the near limit of the overlap with phone range. Bound
    // the work even for a corrupt pose or focal length.
    double step = std::max(.002, 1.4 * r.z * r.z / (k.fx * transverse));
    for (double inv = 0; inv <= .27; inv += step) {
      V v = r + t * inv;
      if (v.z < .35)
        continue;
      Pixel p = k.project(v);
      if (!k.inside(p, 12))
        continue;
      double score = patch.at(b.image, int(p.x + .5), int(p.y + .5));
      bool separate = peak.squared(p) > 16;
      if (score > best) {
        if (separate)
          second = best;
        best = score;
        peak = p;
      } else if (separate)
        second = std::max(second, score);
    }
    if (best < .7 || best - second < .07 || !patch.find(b.image, peak, 3, .84))
      return {};
    V other = k.ray(peak);
    other = other * (1 / norm(other));
    V x = cross(other, r), y = cross(other, t);
    double rho = -dot(x, y) / (dot(y, y) + 1e-12);
    V predicted = r + t * rho;
    if (rho < -.01 || rho > .25 || predicted.z < .35 || k.project(predicted).squared(peak) > 2.25)
      return {};
    double range = 1 / std::max(1e-8, rho);
    double pixelAngle = std::hypot(.8 / a.image.k.fx, .8 / k.fx);
    double angularDrift = .0015 + .00015 * std::abs(b.time - a.time);
    double sigma = uncertainty(range, norm(x), (a.bound + b.bound) / 3, pixelAngle, angularDrift);
    if (!(sigma <= .12 && range <= 30 && rho > 0))
      return Point{u, ray, 0, 0};
    return Point{u, ray, range, sigma};
  }

  void build() {
    for (auto &a : keys) {
      std::vector<std::pair<double, size_t>> partners;
      for (size_t i = 0; i < keys.size(); ++i) {
        auto &b = keys[i];
        double angle = norm((a.pose.q.inverse() * b.pose.q).v);
        V p = a.pose.local(b.pose.p);
        double baseline = std::hypot(p.x, p.y);
        if (angle < .44 && baseline > .08 && norm(p) < 2.5)
          partners.emplace_back(angle - .45 * baseline, i);
      }
      std::sort(partners.begin(), partners.end());
      if (partners.size() < 2)
        continue;
      for (auto u : a.missing) {
        std::optional<Point> best;
        for (size_t j = 0; j < std::min<size_t>(4, partners.size()); j++) {
          auto &b = keys[partners[j].second];
          auto p = triangulate(a, b, u);
          if (!p)
            continue;
          // Confirm on a different phone centre. A shallow or discordant
          // intersection can constrain direction only.
          for (size_t m = 0; m < std::min<size_t>(6, partners.size()); m++) {
            auto &c = keys[partners[m].second];
            if (norm(b.pose.p - c.pose.p) < .10 || norm(a.pose.p - c.pose.p) < .1)
              continue;
            V q = p->range > 0 ? c.pose.local(a.pose.p + p->ray * p->range)
                               : c.pose.q.inverse() * p->ray;
            if (q.z < .35)
              continue;
            auto pixel = c.image.k.project(q);
            Pixel measured = pixel;
            Patch patch(a.image, u, a.image.k.fx / c.image.k.fx);
            if (!patch.find(c.image, measured, 3, .82) || pixel.squared(measured) > 4)
              continue;
            // Compare the actual ray intersections. The longest
            // camera chord may be almost parallel to this feature.
            if (!best || (p->range && (!best->range || p->relative < best->relative)))
              best = p;
            break;
          }
        }
        if (best)
          a.points.push_back(*best);
      }
      a.missing.clear();
    }
  }

  Fit solve(const Image &frame, Pose seed, double &uncertainty) const {
    if (!ready)
      return {};
    std::vector<std::pair<double, size_t>> order;
    for (size_t i = 0; i < keys.size(); i++) {
      auto &k = keys[i];
      double angle = norm((k.pose.q.inverse() * seed.q).v);
      if (angle < .35 && k.points.size() >= 12)
        order.emplace_back(angle + .12 * norm(k.pose.p - seed.p), i);
    }
    std::sort(order.begin(), order.end());
    // Direction-only observations may centre the search. They never
    // enter the metric fit, its inlier count, or the depth map.
    V correction{};
    int rays = 0;
    for (size_t i = 0; i < std::min<size_t>(3, order.size()); i++) {
      auto &k = keys[order[i].second];
      for (auto &p : k.points) {
        if (p.range > 0)
          continue;
        auto v = seed.q.inverse() * p.ray;
        if (v.z < .5)
          continue;
        auto u = frame.k.project(v);
        Patch patch(k.image, p.pixel, k.image.k.fx / frame.k.fx);
        if (!patch.find(frame, u, 5, .85))
          continue;
        V w = frame.k.ray(u);
        correction = correction + cross(w, v) * (1 / norm(w));
        if (++rays >= 60)
          break;
      }
    }
    if (rays >= 18 && norm(correction) / rays < .012)
      seed.q = seed.q * Rotation{correction * (.5 / rays), 1};
    Matches all;
    // One correspondence per live image bin. Prefer a short transfer
    // from a well triangulated phone view when there is a choice.
    // Repeated captures are alternatives, never independent evidence.
    struct Transfer {
      Match match;
      size_t source;
      double variance;
    };
    std::array<int, 60 * 34> used{};
    std::vector<Transfer> choices;
    std::vector<std::pair<V, int>> ends;
    double variance = 0;
    for (size_t i = 0; i < std::min<size_t>(8, order.size()); i++) {
      auto &k = keys[order[i].second];
      // Sites are in raster order. Truncation here can leave a pose
      // supported only across the top strip of a richly textured wall.
      auto n = std::min<size_t>(k.points.size(), 140);
      for (size_t j = 0; j < n; j++) {
        auto &m = k.points[j * k.points.size() / n];
        if (!m.range)
          continue;
        V point = k.pose.p + m.ray * m.range;
        V v = seed.local(point);
        if (v.z < .5)
          continue;
        auto u = frame.k.project(v);
        if (!frame.k.inside(u, 16))
          continue;
        double scale = k.image.k.fx * v.z / (frame.k.fx * k.pose.local(point).z);
        if (!(scale > .5 && scale < 2))
          continue;
        Patch patch(k.image, m.pixel, scale);
        if (!patch.find(frame, u, 6, .82))
          continue;
        auto &bin = used[int(u.x * 60 / frame.k.w) + 60 * int(u.y * 34 / frame.k.h)];
        double transverse = norm(cross(m.ray, seed.p - k.pose.p));
        double var = std::pow(transverse * m.relative, 2) + std::pow(k.bound / 3, 2);
        Transfer transfer{{point, u}, i, var};
        if (!bin) {
          choices.push_back(transfer);
          bin = int(choices.size());
        } else if (choices[bin - 1].variance > var) {
          choices[bin - 1] = transfer;
        }
      }
    }
    for (size_t i = 0; i < std::min<size_t>(8, order.size()); i++) {
      for (auto &choice : choices) {
        if (choice.source != i)
          continue;
        all.push_back(choice.match);
        variance += choice.variance;
      }
      ends.emplace_back(keys[order[i].second].pose.p, int(all.size()));
    }
    auto fit = consensus(frame.k, all, seed, false);
    if (fit.count() < 24 || fit.cells < 5 || fit.count() * 2 < int(all.size()) || fit.rms > 1.48 ||
        norm(fit.pose.p - seed.p) > .05 || norm((fit.pose.q.inverse() * seed.q).v) > .05)
      return {};
    int first = 0;
    std::vector<V> centres;
    for (auto &end : ends) {
      int n = 0;
      for (; first < end.second; first++) {
        auto &m = all[first];
        V v = fit.pose.local(m.point);
        if (v.z > .2 && frame.k.project(v).squared(m.pixel) < 9)
          n++;
      }
      if (n >= 8 && !std::any_of(centres.begin(), centres.end(),
                                 [&](V p) { return norm(p - end.first) < .12; }))
        centres.push_back(end.first);
    }
    if (centres.size() < 2)
      return {};
    uncertainty = std::sqrt(variance / all.size());
    return fit;
  }

  void prepare(const std::vector<Reference> &spin, Pose camera, Camera lens, bool needPad) {
    std::array<bool, 60 * 34> seen{};
    unsigned mask = 0;
    auto visible = [&](V q, int &count) {
      if (q.z < .2)
        return false;
      Pixel u = lens.project(q);
      if (!lens.inside(u, 16))
        return false;
      int bin = int(u.x * 60 / lens.w) + 60 * int(u.y * 34 / lens.h);
      if (!seen[bin]) {
        ++count;
        seen[bin] = true;
        mask |= 1u << (int(4 * u.x / lens.w) + 4 * int(3 * u.y / lens.h));
      }
      return true;
    };
    for (auto &r : spin)
      for (auto &m : r.points) {
        if (norm(m.point - r.pose.p) <= 5)
          visible(camera.local(m.point), stats.lidar);
      }
    bool sparse = needPad || stats.lidar < 80 || __builtin_popcount(mask) < 6;
    if (!sparse)
      return;
    build();
    double left = 0, right = 0;
    std::vector<V> centres;
    for (auto &a : keys) {
      V d = camera.local(a.pose.p);
      if (norm((camera.q.inverse() * a.pose.q).v) < .22) {
        left = std::min(left, d.x);
        right = std::max(right, d.x);
      }
      int count = 0;
      unsigned cells = 0;
      for (auto &p : a.points) {
        if (!p.range)
          continue;
        V q = camera.local(a.pose.p + p.ray * p.range);
        double distance = norm(q);
        if (visible(q, distance <= 5 ? stats.near : distance <= 15 ? stats.middle : stats.far)) {
          auto u = lens.project(q);
          cells |= 1u << (int(4 * u.x / lens.w) + 4 * int(3 * u.y / lens.h));
          ++count;
        }
      }
      if (count >= 24 && __builtin_popcount(cells) >= 5 &&
          !std::any_of(centres.begin(), centres.end(),
                       [&](V v) { return norm(v - a.pose.p) < .12; })) {
        centres.push_back(a.pose.p);
        bound = std::max(bound, a.bound);
      }
    }
    for (auto &a : keys)
      for (auto &p : a.points)
        if (!p.range)
          visible(camera.q.inverse() * p.ray, stats.bearings);
    if (centres.size() >= 3)
      for (auto a : centres)
        for (auto b : centres)
          if (std::hypot(camera.local(a).x - camera.local(b).x,
                         camera.local(a).y - camera.local(b).y) > .35)
            ready = true;
    if (!needPad || ready)
      return;
    // Forecast only. Per source picture, intersect the pad frustum with
    // three prospective positions along each step. Score the weakest view.
    // Occlusions, correspondence and agreement still need a real rescan.
    auto predict = [&](int side, int x, int z) {
      int best = 0;
      for (auto &ref : spin) {
        if (!(ref.bound <= .05 && ref.uncertainty <= .03) || ref.image.periodic())
          continue;
        std::array<int, 3> counts{};
        std::array<unsigned, 3> regions{};
        for (auto &m : ref.points) {
          V q = camera.local(m.point) - V{1.5 * x, 0, -1.5 * z};
          if (q.z < .5 || norm(q) > 5 || norm(m.point - ref.pose.p) > 5)
            continue;
          auto p = lens.project(q);
          if (!lens.inside(p, 16) || Patch(ref.image, m.pixel).energy < 1600)
            continue;
          unsigned region = 1u << (int(4 * p.x / lens.w) + 4 * int(3 * p.y / lens.h));
          for (int j = 0; j < 3; ++j) {
            auto v = q - V{side * (.225 + j * .225), -1.1, 0};
            if (norm(v) <= 5 && lens.inside(lens.project(v), 16)) {
              counts[j]++;
              regions[j] |= region;
            }
          }
        }
        if (std::all_of(regions.begin(), regions.end(), [](unsigned r) { return __builtin_popcount(r) >= 5; }))
          best = std::max(best, *std::min_element(counts.begin(), counts.end()));
      }
      return best;
    };
    stats.leftScore = predict(-1, 0, 0);
    stats.rightScore = predict(1, 0, 0);
    // Distant parallax can supply missing depths. Only suggest that
    // experiment if a single image actually has enough launch bearings.
    for (auto &a : keys) {
      unsigned cells = 0;
      int possible = 0;
      for (auto &u : a.missing) {
        auto q = camera.q.inverse() * (a.pose.q * a.image.k.ray(u));
        if (q.z < .2) continue;
        auto p = lens.project(q);
        if (!lens.inside(p,16)) continue;
        cells |= 1u << (int(4*p.x/lens.w)+4*int(3*p.y/lens.h));
        ++possible;
      }
      if (__builtin_popcount(cells) >= 5 && possible >= 24) {
        if (left > -.65) stats.leftScore = std::max(stats.leftScore, possible);
        if (right < .65) stats.rightScore = std::max(stats.rightScore, possible);
      }
    }
    int best = 23;
    for (auto [x, z] : {std::pair{0, 1}, {-1, 0}, {1, 0}, {0, -1}}) {
      int value = std::max(predict(-1, x, z), predict(1, x, z));
      if (value > best) {
        best = value;
        stats.moveX = x;
        stats.moveZ = z;
      }
    }
    stats.step = std::max(stats.leftScore, stats.rightScore) < 24 ? 2 :
                 stats.leftScore >= stats.rightScore ? -1 : 1;
  }
};
} // namespace vision
