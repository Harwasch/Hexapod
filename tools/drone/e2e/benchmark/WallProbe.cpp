// Offline whole-map ambiguity audit following C's refind/why probe.
// Search counters are diagnostic only. Neither pilot nor tracker reads them.
#include "Chain.hpp"
#include "Field.hpp"
#include "Pad.hpp"
#include "Pivot.hpp"
#include "Search.hpp"
#include <cstdio>
#include <fstream>

using namespace vision;

int main(int argc, char **argv) {
  if (argc != 2) return 2;
  std::ifstream input(argv[1], std::ios::binary);
  if (!input) return 2;
  std::vector<Reference> spin;
  DTLens lens{480, 270, .55, .55 * 16 / 9, .5, .5};
  std::array<uint8_t, 480 * 270> pixels;
  while (input.peek() != EOF) {
    int32_t dims[2];
    DTPose ar;
    input.read(reinterpret_cast<char *>(dims), sizeof dims);
    input.read(reinterpret_cast<char *>(&ar), sizeof ar);
    input.read(reinterpret_cast<char *>(pixels.data()), pixels.size());
    if (!input || spin.size() > 512 || dims[0] < 1 || dims[0] > 480 ||
        dims[1] < 1 || dims[1] > 270) return 2;
    std::vector<float> depth(dims[0] * dims[1]);
    if (!input.read(reinterpret_cast<char *>(depth.data()), depth.size() * sizeof(float))) return 2;
    DTLens grid = lens;
    grid.width = dims[0];
    grid.height = dims[1];
    Image frame(lens, pixels.data());
    Pose pose(ar);
    auto points = lift(frame.corners(), frame.k, Camera(grid), depth.data(), pose);
    if (points.size() >= 12)
      spin.push_back({pose, std::move(points), 0, std::move(frame), 0});
  }
  if (spin.empty()) return 2;
  while (auto n = fread(pixels.data(), 1, pixels.size(), stdin)) {
    if (n != pixels.size()) return 2;
    Image frame(lens, pixels.data());
    Registration q(frame, {}, 0);
    if (!q.advance(spin, 4096)) return 2;
    const auto cells = q.winner < 0 ? 0 : q.fits[q.winner].cells;
    // Keep the weak-match checks ahead of the reflected competitor.
    const char *reason = q.live.size() < 20 ? "image"
                         : q.support < 14 || cells < 5 ? "weak"
                         : 2 * q.reflected >= q.support ? "mirror"
                         : !q.finish(spin, frame, {}, 0).count() ? "twin"
                         : "unique";
    printf("%zu,%d,%d,%d,%s\n", q.live.size(), q.support, cells, q.reflected, reason);
  }
  return ferror(stdin) || ferror(stdout);
}
