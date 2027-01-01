// Offline optical and range probes. The iOS spin recorder does NOT run Window.
#include "Stereo.hpp"
#include <array>
#include <cassert>
#include <cstdio>
#include <fstream>
#include <random>
#include <string>
#include <thread>
using namespace vision;
namespace {
constexpr int W = 1920, H = 1440, N = 256 * 192;
constexpr double F = 1414;
enum Item { Pole, Leg, Thick, Thin, Shelf, Glass, Mirror, Empty, Board };
constexpr double widths[] = {.035, .035, .010, .008, .90, .90, .90, 0, .40};
constexpr int shades[] = {0, 5, 10, 20, 165};

// Phone pixel response: Gaussian optical edge, three shutter samples and
// 45% unsharp mask. Tabulate in native pixels, including the pixel aperture.
struct Edge {
  std::array<double, 1025> values{};
  Edge(double motion) {
    for (int i = 0; i <= 1024; ++i) {
      for (int t = -1; t <= 1; ++t)
        for (double dp : {-.375, -.125, .125, .375}) {
          double x = (i - 512) / 32. + motion * t / 3 + dp;
          values[i] += (.5 + .5 * (1.45 * std::erf(x / (std::sqrt(2.) * .9))
                                    - .45 * std::erf(x / (std::sqrt(2.) * 1.5)))) / 12;
        }
    }
  }
  double operator()(double d) const {
    if (d > 16) return 1;
    if (d < -16) return 0;
    return values[int(512.5 + 32 * d)];
  }
  double band(double a, double b) const { return (*this)(a) + (*this)(b) - 1; }
};

unsigned mix(unsigned i) {
  i ^= i >> 16;
  i *= 0x7feb352dU;
  i ^= i >> 15;
  i *= 0x846ca68bU;
  return i ^ (i >> 16);
}

struct Scene {
  Item item;
  double d, dx, dy, yaw;
  int shade, side;
  unsigned seed;
  double c = std::cos(yaw), s = std::sin(yaw);
  double width = widths[item];
  double above = item == Shelf ? .009 : item == Leg ? .34 : item == Board ? .20 :
                 item == Glass || item == Mirror ? .9 : 1.8;
  double below = item == Leg ? .4 : (item == Shelf || item == Board ? above : 1.2);
  double back = d + (item == Shelf ? .28 : .64);
  Edge horizontal{F * (.2 / d - .174533) / 250}, vertical{0};
  // Origin of each fixture is its visible centre. Long vertical objects
  // continue beyond our scoring band. The shelf is viewed edge on.
  double pixelX(double x, double z) const {
    return W / 2 + F * (c * (x - dx) + s * z) / (c * z - s * (x - dx));
  }
  double left = pixelX(-width / 2, d), right = pixelX(width / 2, d);
  double shadowL = pixelX(-width / 2 + .04, back);
  double shadowR = pixelX(width / 2 + .04, back);
  struct Column {
    double z, x, yScale, opacity, shadow, wallX;
  };
  Column column(double px) const {
    const double u = (px - W / 2) / F, z = d / (c + s * u), x = (c * u - s) * z;
    double a = item == Empty ? 0 : horizontal.band(px - left, right - px);
    return {z, dx + x, F / z, a,
            side && item < Glass ? horizontal.band(px - shadowL, shadowR - px) : 0,
            dx + x * back / d};
  }
  bool inside(const Column &col, double py) const {
    double y = dy + (py - H / 2) / col.yScale;
    return item != Empty && std::abs(col.x) < width / 2 && y > -above && y < below;
  }
  // Printed texture either side of the white test strip gives stereo a
  // background at a different distance even for the blank-wall control.
  static double ink(double x, double y, double pitch) {
    unsigned i = int(std::floor(x / pitch)), j = int(std::floor(y / pitch));
    return int(mix(i * 397U + j) & 127) - 63;
  }
  double signal(const Column &col, double py) const {
    double v = py - H / 2, y = dy + v / col.yScale;
    const double wallY = dy + v * back / (d * col.yScale);
    double bg = 210;
    if (std::abs(col.wallX) > .24 || std::abs(wallY) > .30)
      bg = 145 + ink(col.wallX, wallY, .033);
    if (col.shadow != 0)
      bg -= 32 * col.shadow * vertical.band((above + wallY - .04) * col.yScale * d / back,
                                            (below - wallY + .04) * col.yScale * d / back);
    if (col.opacity == 0) return bg;
    const double alpha = col.opacity * vertical.band((above + y) * col.yScale,
                                                       (below - y) * col.yScale);
    double face = 210 - shade;
    if (item == Board) face = 138 + ink(col.x, y, .025);
    if (item == Glass || item == Mirror) face = bg - shade;
    if (side && item < Shelf) face += std::clamp(col.x / width, -.5, .5) * 32;
    return bg + alpha * (face - bg);
  }
};

struct Output {
  std::array<uint8_t, N> luma{}, mask{};
  std::array<float, N> depth{};
  template<class T> static void write(std::ostream &out, const T &a) {
    out.write(reinterpret_cast<const char *>(a.data()), sizeof(a[0]) * a.size());
  }
};

// Use a fixed residual noise field per exposure across paired contrast trials.
// Shot-like variance plus read noise, in processed 8-bit luma units.
struct Noise {
  std::array<double, 65536> samples{};
  Noise() {
    std::mt19937 rng(888);
    std::normal_distribution<double> n;
    for (auto &x : samples) x = n(rng);
  }
  uint8_t pixel(double v, unsigned key, double bin = 1) const {
    const double sigma = std::sqrt(2.25 + .032 * std::max(0., v));
    return uint8_t(std::clamp(v + sigma * samples[mix(key) & 65535] / bin + .5, 0., 255.));
  }
} const noise;

// Inspect a high-resolution profile at a known location. This is a visibility
// check only. Neither the response nor the truth mask is supplied to stereo.
double profile(const Scene &sc) {
  bool shelf = sc.item == Shelf;
  double width = shelf ? .018 : sc.width;
  if (sc.item == Empty || sc.item == Glass || sc.item == Mirror) return 0;
  auto mean = [&](double shift) {
    double sum = 0;
    for (int i = -8; i <= 8; ++i) {
      double x = shelf ? i * .003 : shift, y = shelf ? shift : i * .003;
      int u = int(sc.pixelX(x, sc.d));
      auto col = sc.column(u + .5);
      int v = int(H / 2 + (y - sc.dy) * col.yScale);
      sum += noise.pixel(sc.signal(col, v + .5), sc.seed + u + W * v);
    }
    return sum / 17;
  };
  // Use the stronger of the two flanks. At oblique light one can be in shadow.
  double centre = mean(0), offset = width / 2 + .005;
  return std::max(std::abs(mean(offset) - centre), std::abs(mean(-offset) - centre));
}

Image picture(const Scene &sc, Output &out) {
  // The spin takes one native luma sample per depth pixel.
  for (int x = 0; x < 256; ++x) {
    int u = (2 * x + 1) * W / 512;
    auto col = sc.column(u + .5);
    for (int y = 0; y < 192; ++y) {
      int v = (2 * y + 1) * H / 384;
      out.luma[y * 256 + x] = noise.pixel(sc.signal(col, v + .5), sc.seed + u + W * v);
    }
  }
  // DroneTrack Image limits width to 480 and averages 4 x 4. Integrate
  // the native samples and draw their combined noise once per bin.
  std::vector<uint8_t> px(480 * 360);
  for (int x = 0; x < 480; ++x) {
    Scene::Column cols[4];
    for (int j = 0; j < 4; ++j) cols[j] = sc.column(x * 4 + j + .5);
    for (int y = 0; y < 360; ++y) {
      double sum = 0;
      for (auto &col : cols)
        for (int k = 0; k < 4; ++k) sum += sc.signal(col, y * 4 + k + .5);
      px[y * 480 + x] = noise.pixel(sum / 16, sc.seed + 4 * x + W * 4 * y, 4);
    }
  }
  return Image({480, 360, F / W, F / H, .5, .5}, px.data());
}

// Approximate 24 x 24 time-of-flight footprints. Record sensitivity to spot
// diameter without using a second camera or inventing IR range from colour.
void range(const Scene &sc, Output &out, std::array<int, 3> &hits) {
  std::mt19937 g(sc.seed);
  std::normal_distribution<double> gaussian;
  for (int j = 0; j < 24; ++j) {
    for (int i = 0; i < 24; ++i) {
      double u = (i + .5) * W / 24, v = (j + .5) * H / 24;
      auto col = sc.column(u);
      bool foreground = false;
      for (int spot = 0; spot < 3; ++spot) {
        int samples = 0;
        if (sc.item != Glass && sc.item != Mirror)
          for (int a = -2; a <= 2; ++a)
            for (int b = -2; b <= 2; ++b)
              samples += sc.inside(sc.column(u + a * .002 * spot * F), v + b * .002 * spot * F);
        if (spot == 1) foreground = samples >= 13;
        if (samples >= 13 && std::abs(col.x) < .08 &&
            std::abs(sc.dy + (v - H / 2) / col.yScale) < .08) ++hits[spot];
      }
      const int x = int(u * 256 / W), y = int(v * 192 / H), index = y * 256 + x;
      const double z = foreground ? col.z : col.z * sc.back / sc.d;
      double sigma = .0003 + .001 * (z - .4);
      if (z > 1) sigma = .0009 * z * z;
      float value = float(z + gaussian(g) * sigma);
      for (int b = -2; b <= 2; ++b) {
        for (int a = -2; a <= 2; ++a) {
          int k = index + a + b * 256;
          if (std::abs(int(out.luma[index]) - out.luma[k]) > 12) continue;
          out.depth[k] = value;
          out.mask[k] = (a || b) ? 1 : 2;
        }
      }
    }
  }
}

void trial(std::ostream &out, Item item, double d, int phase, int shade, int side) {
  const double shiftX = ((phase + .5) / 8 - .5) * d * W / (24 * F);
  const double shiftY = (((3 * phase + 2) % 8 + .5) / 8 - .5) * d * H / (24 * F);
  const double angles[] = {-6, 1, 16};
  Window window;
  int stereo = 0, published = 0, visible = 0;
  std::array<int, 3> hits{};
  std::vector<Output> frames(3);
  for (int n = 0; n < 3; ++n) {
    const unsigned seed = mix(41 + 3 * phase + n);
    Scene sc{item, d, (n - 1) * .08 + shiftX, shiftY, angles[n] * M_PI / 180, shade, side, seed};
    visible += profile(sc) >= 9;
    auto image = picture(sc, frames[n]);
    range(sc, frames[n], hits);
    Pose pose;
    pose.p = {sc.dx + ((phase + n) % 5 - 2) * .0004, sc.dy, -d};
    pose.q = {{0, -std::sin(sc.yaw / 2), 0}, std::cos(sc.yaw / 2)};
    Observation now{std::move(image), pose, {}, 10 + .4 * n};
    float depths[64 * 36] = {};
    const double error = window.measure(now, depths, 64, 36, .01);
    window.append(now);
    if (error <= 0 || error > .25) continue;
    for (int k = 0; k < 64 * 36; ++k) {
      if (!(depths[k] > 0)) continue;
      ++published;
      double u = (k % 64 + .5) * W / 64, v = (k / 64 + .5) * H / 36;
      auto col = sc.column(u);
      auto p = pose.world(V{(u - W / 2) / F, (v - H / 2) / F, 1} * depths[k]);
      if (sc.inside(col, v) && std::abs(p.x) < .08 && std::abs(p.y) < .08 &&
          std::abs(p.z) < .08) ++stereo;
    }
  }
  double header[] = {double(item), d, double(phase), double(shade), double(side), shiftX, shiftY,
                     double(visible), double(published), double(stereo),
                     double(hits[0]), double(hits[1]), double(hits[2])};
  out.write(reinterpret_cast<const char *>(header), sizeof(header));
  for (auto &frame : frames) {
    Output::write(out, frame.luma);
    Output::write(out, frame.depth);
    Output::write(out, frame.mask);
  }
}
} // namespace

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  int phases = std::stoi(argv[2]);
  if (phases < 1 || phases > 8) return 2;
  std::vector<std::thread> workers;
  for (double d : {.5, 1., 2., 3.}) {
    workers.emplace_back([=]() {
      std::ofstream out(std::string(argv[1]) + "/range" + std::to_string(int(2 * d)),
                        std::ios::binary);
      out.exceptions(std::ios::badbit | std::ios::failbit);
      for (int i = 0; i <= Board; ++i) {
        for (int phase = 0; phase < phases; ++phase)
          for (int shade : shades)
            for (int side : {0, 1})
              if (i < Empty || (shade == 0 && !side))
                trial(out, Item(i), d, phase, shade, side);
        std::fprintf(stderr, "%.1fm item %d complete\n", d, i);
      }
      out.close();
    });
  }
  for (auto &thread : workers) thread.join();
}
