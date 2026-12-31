#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

// Full-size simulation buffers. Project from optical coordinates to the
// previous exposure's optical frame with a row-major 3x4 rigid transform.
typedef struct {
  int w, h;
  float fx, fy, cx, cy;
  float exposure, readout, dt, light, gain;
  uint32_t seed;
  int noise;
} Optics;
typedef struct {
  float smear, skew, mean;
} OpticalStats;

OpticalStats exposeRGB(Optics, const float *matrix, const float *depth,
                       const uint8_t *source, uint8_t *target, uint8_t *gray);
#ifdef __cplusplus
}
#endif
