#include "PhoneStereo.hpp"

struct DTPhone {
  vision::phone::Window window;
};

DTPhone *dt_phone_create() { return new DTPhone; }
void dt_phone_free(DTPhone *p) { delete p; }

double dt_phone_read(DTPhone *p, DTLens lens, const uint8_t *image, DTPose pose,
                     double time, float *depth, float *warning) {
  auto &window = p->window;
  vision::phone::Observation now{vision::Image(lens, image, 1920), vision::Pose(pose), {}, time};
  window.possible.clear();
  // Provisional AR scale sigma, plus the existing common error floor.
  double error = window.measure(now, depth, 64, 36, .02);
  if (auto data = window.possibleData(64 * 36))
    std::copy_n(data, 64 * 36, warning);
  window.append(now);
  return error;
}
