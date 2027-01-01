#pragma once
#include "Search.hpp"
#include "Still.hpp"

namespace vision {
// Where one picture alone places the camera. The search covers the whole
// phone scan in both orientations. The running position, the motion and the
// readings cannot start it, narrow it or break a tie in it. They only decide
// when to look: a moving camera would add its speed to the error.
struct Proof {
  struct Answer {
    Pose camera;
    double horizontal = 0, vertical = 0, time = 0;
    uint64_t id = 0;
  };
  static constexpr double interval = 1;
  // Readings of at most 0.15 m/s can hide another 0.127 m/s. Exposure can
  // be 80 ms from the time a picture arrives.
  static constexpr double calm = .15, hurry = (calm + .127) * .08;
  // One slice of the search for each picture.
  static constexpr int budget = 16;

  std::optional<Registration> scan;
  std::optional<Answer> answer;
  Thumb view, last;
  double began = -1e10;

  void reset() {
    scan.reset();
    answer.reset();
  }

  // Fixes after `suspect` may repeat an older view under fresh noise.
  void distrust(double suspect) {
    if (scan && scan->time > suspect)
      scan.reset();
    if (answer && answer->time > suspect)
      answer.reset();
  }

  void look(const Image &frame, double time) {
    if (scan || time - began < interval)
      return;
    Thumb now(frame);
    if (last.motion(now) < Stillness::pixels)
      return;
    DTPrior nothing{};
    nothing.yaw = nothing.pitch = nothing.gimbal = nothing.altitude = NAN;
    nothing.velocity = {NAN, NAN, NAN};
    began = time;
    view = std::move(now);
    scan.emplace(frame, nothing, time);
  }

  void advance(const std::vector<Reference> &spin) {
    if (!scan || !scan->advance(spin, budget))
      return;
    answer = settle(spin);
    if (answer)
      last = std::move(view);
    scan.reset();
  }

  // Match whole patches of the phone pictures around a candidate. A part
  // takes every second landmark.
  static Fit check(const std::vector<Reference> &spin, const Image &image, Pose seed, int radius,
                   int part = -1) {
    std::vector<std::pair<double, size_t>> order;
    for (size_t i = 0; i < spin.size(); i++) {
      double angle = norm((spin[i].pose.q.inverse() * seed.q).v);
      if (angle < .45)
        order.emplace_back(angle + .04 * norm(spin[i].pose.p - seed.p), i);
    }
    std::sort(order.begin(), order.end());
    Matches all;
    for (size_t i = 0; i < std::min<size_t>(4, order.size()); i++) {
      auto &ref = spin[order[i].second];
      Matches source;
      const size_t n = std::min<size_t>(ref.points.size(), 200);
      for (size_t j = 0; j < n; j++)
        if (part < 0 || int(j % 2) == part) {
          auto &p = ref.points[j * ref.points.size() / n];
          source.push_back({p.point, p.pixel});
        }
      auto m = follow(ref.image, ref.pose, source, image, seed, radius, .8);
      all.insert(all.end(), m.begin(), m.end());
    }
    auto fit = consensus(image.k, all, seed, false);
    if (fit.count() * 2 < int(all.size()))
      return {};
    return fit;
  }

  // The scan must have seen the air at this place: the phone was there, or
  // the landmarks around its direction in some phone picture lie behind it.
  static bool inside(const std::vector<Reference> &spin, V p) {
    for (auto &ref : spin) {
      if (norm(ref.pose.p - p) < .5)
        return true;
      V q = ref.pose.local(p);
      if (q.z < .2)
        continue;
      auto u = ref.image.k.project(q);
      if (!ref.image.k.inside(u, 8))
        continue;
      int beyond = 0, before = 0;
      const double reach = ref.image.k.w / 12.;
      for (auto &m : ref.points)
        if (m.pixel.squared(u) < reach * reach)
          ++(ref.pose.local(m.point).z > q.z + .1 ? beyond : before);
      if (beyond >= 3 && before == 0)
        return true;
    }
    return false;
  }

  // Three standard deviations of the camera centre, across and up, from the
  // layout of the matched points. Neighbouring points share their error, so
  // no more than four count in each of the twelve picture areas.
  static std::optional<std::pair<double, double>> spread(const Camera &k, const Fit &fit) {
    double a[6][12] = {};
    for (auto &match : fit.inliers) {
      V r = fit.pose.local(match.point);
      double z = 1 / r.z, x = r.x * z, y = r.y * z;
      double j[6] = {z, 0, -x * z, -x * y, 1 + x * x, -y};
      double l[6] = {0, z, -y * z, -1 - y * y, x * y, x};
      for (int i = 0; i < 6; i++)
        for (int b = 0; b < 6; b++)
          a[i][b] += j[i] * j[b] + l[i] * l[b];
    }
    for (int i = 0; i < 6; i++)
      a[i][6 + i] = 1;
    for (int i = 0; i < 6; i++) {
      int top = i;
      for (int j = i + 1; j < 6; j++)
        if (std::abs(a[j][i]) > std::abs(a[top][i]))
          top = j;
      if (!(std::abs(a[top][i]) > 1e-9))
        return {};
      if (top != i)
        std::swap(a[i], a[top]);
      const double s = 1 / a[i][i];
      for (auto &v : a[i])
        v *= s;
      for (int j = 0; j < 6; j++) {
        if (j == i)
          continue;
        const double f = a[j][i];
        for (int b = 0; b < 12; b++)
          a[j][b] -= f * a[i][b];
      }
    }
    const double share = std::max(1., fit.count() / (4. * fit.cells));
    const double pixel = std::max(.5, fit.rms) / k.fx, scale = pixel * pixel * share;
    auto covariance = [&](V p, V q) {
      V u = fit.pose.q.inverse() * p, v = fit.pose.q.inverse() * q;
      const double c[3] = {u.x, u.y, u.z}, d[3] = {v.x, v.y, v.z};
      double sum = 0;
      for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++)
          sum += c[i] * a[i][6 + j] * d[j];
      return sum * scale;
    };
    const V e{1, 0, 0}, n{0, 0, 1}, g{0, 1, 0};
    // The largest over every level direction.
    const double x = covariance(e, e), z = covariance(n, n), up = covariance(g, g);
    const double level = (x + z) / 2 + std::hypot((x - z) / 2, covariance(e, n));
    if (!(level >= 0 && up >= 0 && level < 1 && up < 1))
      return {};
    return std::make_pair(3 * std::sqrt(level), 3 * std::sqrt(up));
  }

  std::optional<Answer> settle(const std::vector<Reference> &spin) const {
    auto &query = scan->query;
    auto first = scan->finish(spin, query, scan->prior, scan->time);
    if (first.count() < 20)
      return {};
    auto coarse = check(spin, query, first.pose, 8);
    if (coarse.count() < 40)
      return {};
    auto fit = check(spin, query, coarse.pose, 3);
    auto strong = [](const Fit &f, int count) {
      return f.count() >= count && f.cells >= 6 && f.rms <= 1.48;
    };
    auto apart = [](Pose a, Pose b) {
      return norm(a.p - b.p) > .15 || norm((a.q.inverse() * b.q).v) > .08;
    };
    if (!strong(fit, 40) || apart(fit.pose, first.pose) || !inside(spin, fit.pose.p))
      return {};
    // Descriptors may have missed most of a second place that looks the same.
    // Give every other place they proposed the same full check.
    for (auto &other : scan->fits) {
      if (!apart(other.pose, fit.pose) || 4 * other.count() < first.count())
        continue;
      auto twin = check(spin, query, other.pose, 8);
      if (apart(twin.pose, fit.pose) && 2 * twin.count() >= fit.count())
        return {};
    }
    // Two fits without a common landmark show what the spread cannot, such
    // as one wrong surface.
    auto a = check(spin, query, fit.pose, 3, 0), b = check(spin, query, fit.pose, 3, 1);
    auto limits = spread(query.k, fit);
    if (!strong(a, 20) || !strong(b, 20) || !limits)
      return {};
    const V gap = a.pose.p - b.pose.p;
    // The same charge for the phone's depth error as in the running position.
    double range = 0, depth = 0;
    for (auto &m : fit.inliers)
      range += fit.pose.local(m.point).z;
    for (auto &ref : spin)
      depth = std::max(depth, ref.uncertainty);
    const double common = .01 + hurry + 3 * depth * range / fit.count() / std::sqrt(fit.cells / 2.);
    uint64_t id = 1469598103934665603u;
    for (auto p : query.pixels)
      id = (id ^ p) * 1099511628211u;
    return Answer{fit.pose, common + limits->first + std::hypot(gap.x, gap.z),
                  common + limits->second + std::abs(gap.y), scan->time, id};
  }
};
} // namespace vision
