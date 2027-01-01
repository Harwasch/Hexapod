#pragma once
#include "Motion.hpp"
#include <limits>

namespace vision {
// Averaging 4x4 pixels removes most of the sensor noise and keeps enough
// contrast to see the whole picture move by a few hundredths of a pixel.
struct Thumb {
  static constexpr int cell = 4;
  // Variance that fresh noise can add to the difference of two averages:
  // four grey levels per pixel in each picture.
  static constexpr double noise = 2. * 4 * 4 / (cell * cell);
  int w = 0, h = 0;
  std::vector<float> value;
  Thumb() = default;
  explicit Thumb(const Image &image) : w(image.k.w / cell), h(image.k.h / cell), value(w * h) {
    for (int y = 0; y < h * cell; y++)
      for (int x = 0; x < w * cell; x++)
        value[y / cell * w + x / cell] += image.pixels[y * image.k.w + x] / float(cell * cell);
  }
  // Root mean square motion in full pixels over a 4x3 grid, or infinity
  // if the pictures differ by more than such a small motion explains.
  // Separate cells also see a move straight ahead, which has no mean.
  double motion(const Thumb &next) const {
    constexpr double inf = std::numeric_limits<double>::infinity();
    if (w != next.w || h != next.h || w < 12 || h < 9)
      return inf;
    double sum = 0, weight = 0, slope = 0, change = 0;
    int all = 0;
    for (int row = 0; row < 3; row++)
      for (int column = 0; column < 4; column++) {
        double xx = 0, xy = 0, yy = 0, xt = 0, yt = 0, tt = 0;
        int n = 0;
        for (int y = std::max(1, row * h / 3); y < std::min(h - 1, (row + 1) * h / 3); y++)
          for (int x = std::max(1, column * w / 4); x < std::min(w - 1, (column + 1) * w / 4);
               x++) {
            int i = y * w + x;
            double gx = (value[i + 1] - value[i - 1]) / 2, gy = (value[i + w] - value[i - w]) / 2;
            double t = next.value[i] - value[i];
            xx += gx * gx, xy += gx * gy, yy += gy * gy;
            xt += gx * t, yt += gy * t, tt += t * t;
            n++;
          }
        slope += xx + yy;
        change += tt;
        all += n;
        double det = xx * yy - xy * xy;
        if (det < 1e-3 * (xx + yy) * (xx + yy) || xx + yy < 100)
          continue;
        double u = (yy * xt - xy * yt) / det, v = (xx * yt - xy * xt) / det;
        // Noise alone moves a weakly textured cell. Take that part off.
        double spread = std::clamp((tt - u * xt - v * yt) / n, 0., noise);
        sum += (u * u + v * v - spread * (xx + yy) / det) * (xx + yy);
        weight += xx + yy;
      }
    if (!(weight > 0) || change > .1 * slope + noise * all)
      return inf;
    return cell * std::sqrt(std::max(0., sum / weight));
  }
};

// A decoder or camera that hangs can repeat one view under fresh noise.
// To a tracker that looks like a drone standing perfectly still. Only
// the speed readings can tell the two apart.
struct Stillness {
  enum Verdict {
    moved,   // the view differs from the last one that counted
    resting, // the same view, and a fresh packet says the drone stands still
    waiting, // the same view, and the last calm packet is getting old
    frozen   // the same view while the packets report motion, or none came
  };
  static constexpr double pixels = .1;
  Thumb held;
  DTPrior start{};
  double since = -1e10, calm = -1e10, last = -1e10;
  double walked = 0, speed = 0, heard = 0, turn = 0;
  // Fixes taken after this time may all repeat one older view.
  double suspect = 1e10;
  bool doubt = false;
  Verdict verdict = moved;

  static bool fresh(const DTPrior &packet, double now) {
    return packet.received <= now && now - packet.received <= .15;
  }
  static bool quiet(const DTPrior &packet) { return norm(packet.velocity) < .15; }

  // How far the drone can have gone unseen: what the readings add up to,
  // and 3.2 m/s^2 since the newest calm one was measured. That takes the
  // normal radio delay. A reading cannot say that it is older.
  double hidden(double now) const {
    double t = now - calm + .055;
    return verdict == moved ? 0 : walked + Delay::acceleration * t * t / 2;
  }

  // The largest speed that can hide behind an ageing calm packet.
  double rush(double now) const {
    return verdict == waiting ? .15 + Delay::acceleration * (now - calm + .055) : 0;
  }

  // How far the packets say that the camera turned behind an unmoving view.
  double turned() const {
    return verdict == moved ? 0 : verdict == resting ? turn : 1e10;
  }

  // Every packet counts, also those that come with a dark picture.
  void listen(const DTPrior &packet, double now) {
    if (fresh(packet, now)) {
      auto turned = [](double a, double b) {
        return std::abs(std::remainder(a - b, 2 * std::acos(-1.))) > .03;
      };
      // Without both angles nothing is known about a turn.
      const double angle = std::abs(std::remainder(packet.yaw - start.yaw, 2 * std::acos(-1.))) +
                           std::abs(packet.gimbal - start.gimbal);
      turn = angle <= 1 ? std::max(turn, angle) : 1e10;
      walked += std::max(speed, norm(packet.velocity)) * (now - heard);
      if (!quiet(packet) || !(walked < .03) || packet.received - last > .35 ||
          turned(packet.yaw, start.yaw) || turned(packet.gimbal, start.gimbal))
        doubt = true;
      calm = last = packet.received;
      speed = norm(packet.velocity);
    }
    heard = now;
  }

  Verdict see(const Image &image, const DTPrior &packet, double now) {
    Thumb next(image);
    const bool known = fresh(packet, now);
    suspect = 1e10;
    if (!(held.motion(next) < pixels)) {
      // Keep the copies only if calm packets came with them and after them.
      if (verdict != moved && (verdict != resting || !known || !quiet(packet)))
        suspect = since;
      held = std::move(next);
      start = packet;
      since = now;
      walked = turn = 0;
      doubt = false;
      calm = known && quiet(packet) ? packet.received : -1e10;
      return verdict = moved;
    }
    // Once doubted, only a view that moves again can clear it. A reversing
    // drone passes through zero speed far from the frozen picture.
    // The packet that came with the first view knows nothing of this one.
    const bool agreed = known && !(packet.received <= start.received);
    verdict = doubt || now - calm > .3 ? frozen : agreed ? resting : waiting;
    if (verdict != resting)
      suspect = since;
    return verdict;
  }
};
} // namespace vision
