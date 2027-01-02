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
  float white, readNoise;
} Optics;
typedef struct {
  float smear, skew, mean, frameMotion;
} OpticalStats;

OpticalStats exposeRGB(Optics, const float *matrix, const float *depth,
                       const uint8_t *source, uint8_t *target, uint8_t *gray);
#ifdef __cplusplus
}
#endif

#ifdef __cplusplus
extern "C" {
#endif
// Simulator only. Grid 128^3, centred at the pad. Emit each changed index
// once per transition (unknown to clear or either to permanently occupied).
int ceilingRays(const float *z, int w, int h, const double *basis,
                uint8_t *grid, int32_t *changed, int capacity);
#ifdef __cplusplus
}
#endif

#ifdef __cplusplus
extern "C" {
#endif
// Display-code luminance processing on an already exposed indoor picture.
void indoorPicture(int w, int h, int radius, float threshold, float detail,
                   float contrast, uint8_t *rgb, uint8_t *gray);
#ifdef __cplusplus
}
#endif
