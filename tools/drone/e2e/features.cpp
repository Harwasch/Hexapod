// Offline evidence only. Use C's own periodicity check and BRIEF detector on
// both planes. Count image corners separately from successful 3D associations.
#include "Features.hpp"
#include <cstdio>

int main() {
  std::array<uint8_t, 480 * 270> frame;
  DTLens lens{480, 270, .55, .55 * 16 / 9, .5, .5};
  while (auto n = fread(frame.data(), 1, frame.size(), stdin)) {
    if (n != frame.size()) return 1;
    vision::Image image(lens, frame.data());
    printf("%zu %d\n", image.corners().size(), image.periodic());
  }
  return ferror(stdin) || ferror(stdout);
}
