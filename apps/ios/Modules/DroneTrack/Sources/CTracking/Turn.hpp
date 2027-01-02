#pragma once
#include "Geometry.hpp"
#include <limits>
#include <unordered_map>

namespace vision {
// Of a symmetric 6x6 matrix on the left. The inverse ends up on the right.
inline bool invert(double (&a)[6][12]) {
  for (int i = 0; i < 6; i++)
    a[i][6 + i] = 1;
  for (int i = 0; i < 6; i++) {
    int top = i;
    for (int j = i + 1; j < 6; j++)
      if (std::abs(a[j][i]) > std::abs(a[top][i]))
        top = j;
    if (!(std::abs(a[top][i]) > 1e-9))
      return false;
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
  return true;
}

// Three standard deviations of a fix's position, in metres, from the scatter
// of its own points. Errors that the next picture shares are not in it.
inline double scatter(const Camera &k, const Fit &fit) {
  constexpr double inf = std::numeric_limits<double>::infinity();
  double a[6][12] = {};
  double squares = 0;
  for (auto &match : fit.inliers) {
    const V r = fit.pose.local(match.point);
    const double z = 1 / r.z, x = r.x * z, y = r.y * z;
    const double j[6] = {z, 0, -x * z, -x * y, 1 + x * x, -y};
    const double l[6] = {0, z, -y * z, -1 - y * y, x * y, x};
    for (int i = 0; i < 6; i++)
      for (int b = 0; b < 6; b++)
        a[i][b] += j[i] * j[b] + l[i] * l[b];
    squares += k.project(r).squared(match.pixel);
  }
  const int spare = 2 * fit.count() - 6;
  if (spare <= 0 || !invert(a))
    return inf;
  return 3 * std::sqrt(squares / spare * (a[0][6] + a[1][7] + a[2][8])) / k.fx;
}

// How far the rotation of a fix can be from the truth at the exposure. Only
// for fixes on landmarks of the phone scan. The position limit cannot stand
// in for it: a turn moves far surfaces, and by more the farther they are.
struct Turn {
  // Assumed steady part, 0.29 degrees or 1.3 pixels of a wide 480 pixel view:
  // optical centre, focal length, row delay. Nothing in flight shows it.
  static constexpr double steady = .005;
  struct Origin {
    V phone;
    double depth = 0, bound = 0;
    size_t key = 0;
  };
  struct Hash {
    size_t operator()(const std::array<double, 3> &v) const {
      size_t h = 0;
      for (double x : v)
        h = (h ^ std::hash<double>{}(x)) * 1099511628211u;
      return h;
    }
  };
  // Which phone picture measured a landmark.
  std::unordered_map<std::array<double, 3>, Origin, Hash> origins;

  size_t keys = 0;

  template <class Points> void add(const Points &points, V phone, double depth, double bound) {
    for (auto &f : points)
      origins[{f.point.x, f.point.y, f.point.z}] = {phone, depth, bound, keys};
    ++keys;
  }

  // Radians, or infinity if the landmarks cannot tell.
  double bound(const Camera &k, const Fit &fit) const {
    constexpr double inf = std::numeric_limits<double>::infinity();
    double a[6][12] = {};
    // What each kind of error pushes, summed over each of the twelve picture
    // areas: a shift across, a shift down and all depths too long.
    double push[12][3][6] = {};
    // A phone picture placed wrongly moves all its landmarks together, along
    // one of three axes. Alone that turns nothing. Against another it does.
    std::unordered_map<size_t, std::array<std::array<double, 6>, 3>> moved;
    int count[12] = {};
    for (auto &match : fit.inliers) {
      auto found = origins.find({match.point.x, match.point.y, match.point.z});
      if (found == origins.end())
        return inf;
      const Origin &origin = found->second;
      V r = fit.pose.local(match.point);
      const double z = 1 / r.z, x = r.x * z, y = r.y * z;
      const double j[6] = {z, 0, -x * z, -x * y, 1 + x * x, -y};
      const double l[6] = {0, z, -y * z, -1 - y * y, x * y, x};
      V d = fit.pose.q.inverse() * (match.point - origin.phone) * (3 * origin.depth);
      const double du = (d.x - x * d.z) * z, dv = (d.y - y * d.z) * z;
      auto &key = moved[origin.key];
      const double gap = origin.bound * z;
      const int cell = int(4 * match.pixel.x / k.w) + 4 * int(3 * match.pixel.y / k.h);
      if (cell < 0 || cell >= 12)
        continue;
      ++count[cell];
      for (int i = 0; i < 6; i++) {
        for (int b = 0; b < 6; b++)
          a[i][b] += j[i] * j[b] + l[i] * l[b];
        push[cell][0][i] += j[i];
        push[cell][1][i] += l[i];
        push[cell][2][i] += j[i] * du + l[i] * dv;
        key[0][i] += j[i] * gap;
        key[1][i] += l[i] * gap;
        key[2][i] -= (j[i] * x + l[i] * y) * gap;
      }
    }
    if (!invert(a))
      return inf;
    auto turned = [&](const double *p) {
      V t{};
      for (int b = 0; b < 6; b++)
        t = t + V{a[3][6 + b], a[4][6 + b], a[5][6 + b]} * p[b];
      return t;
    };
    // Landmarks of one area share the error of their surface and of the blur
    // there. Areas differ, so their pixel errors add as a root of squares.
    // Depth errors can also run along a whole wall: add those in full.
    double pixels = 0, depth = 0, phone = 0;
    for (int c = 0; c < 12; c++) {
      if (!count[c])
        continue;
      const V u = turned(push[c][0]), v = turned(push[c][1]);
      pixels += dot(u, u) + dot(v, v);
      depth += norm(turned(push[c][2]));
    }
    for (auto &[key, axes] : moved) {
      V sum{};
      for (auto &axis : axes) {
        const V t = turned(axis.data());
        sum = sum + V{t.x * t.x, t.y * t.y, t.z * t.z};
      }
      // The most that any direction of the same length can turn.
      phone += std::sqrt(sum.x + sum.y + sum.z);
    }
    const double shift = 1.5 * std::max(.5, fit.rms) / k.fx;
    const double turn = steady + shift * std::sqrt(pixels) + depth + phone;
    return turn < .5 ? turn : inf;
  }
};
} // namespace vision
