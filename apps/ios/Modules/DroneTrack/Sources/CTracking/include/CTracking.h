#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

// Private bridge. Buffers are borrowed for one call. Poses on the boundary are ARKit.
typedef struct DTState DTState;
typedef struct {
  double x, y, z;
} DTVec;
typedef struct {
  DTVec p;
  double x, y, z, w;
} DTPose;
typedef struct {
  int width, height;
  double fx, fy, cx, cy;
} DTLens;
typedef struct {
  DTVec velocity;
  DTVec offset;
  double altitude, pitch, gimbal, yaw, lag, sampleTime;
  DTPose hint;
  int hasHint, grounded, landing;
} DTPrior;
typedef struct {
  DTPose pose;
  double error, confidence;
  int support;
  double relative;
  DTPose body;
  DTVec velocity;
  int hasVelocity;
  double texture;
} DTResult;
typedef struct {
  int keyframes, landmarks, loops, bearings, metric, anchored;
  double path, sigma, speedScale;
  DTVec bias;
  int depthReason;
  double geometry, quality, innovation;
  int precise, cells;
  double rms;
  // Contributions to relative depth variance on the last measured grid.
  double commonVariance, motionVariance, stereoVariance, edgeVariance, footprintVariance;
} DTMapStats;
typedef struct {
  int valid, matches, distant;
  double yaw, angularError, relative;
  int landmarks, inliers, cells;
  double rms;
  DTPose resection;
} DTField;
DTField dt_field(DTState *, DTLens, const uint8_t *, double, DTPose, double, double, double,
                 float *, int, int);
double dt_floor(DTState *, double);
void dt_commit(DTState *, double, double, int);
double dt_projected_bound(const DTState *, double, double);
void dt_recover(DTState *, int);
void dt_drop_bridge(DTState *, double);
int dt_rotation(DTLens, const uint8_t *, const uint8_t *, double, double, double);
typedef struct {
  DTVec point, origin;
  double minimum, maximum, quality, sigma;
  int fixed;
} DTLandmark;
int dt_forecast(const DTState *, DTPose, DTLens, DTLandmark *, int, int *, int *);
double dt_endpoint(const DTState *);
DTMapStats dt_stats(const DTState *);
DTState *dt_create(void);
void dt_free(DTState *);
int dt_add(DTState *, DTLens, const uint8_t *, DTLens, const float *, DTPose, double, double,
           double);
typedef struct {
  int lidar, near, middle, far, bearings, step;
} DTSurvey;
DTSurvey dt_survey(const DTState *);
int dt_prepare(DTState *, DTPose, DTVec, DTLens);
DTResult dt_track(DTState *, DTLens, const uint8_t *, double, DTPrior, float *, int, int);
void dt_reset(DTState *);

typedef struct {
  DTPose pose;
  DTVec offset;
  double best, runner, angle, scale, error;
  double light[4];
  int rejection; // 11 window, 12 coverage, 13 texture, 14 ambiguity, 15 fit, 16 split, 17 light
} DTRegistration;
DTRegistration dt_pad_search(DTLens, DTPose, const uint8_t *, DTLens, DTPose, const uint8_t *,
                             DTVec, double, double);

typedef struct {
  int left, top, right, bottom, matched;
  double offset, rms, worstBlock, peak, bias, broadBias;
  int failure; // First veto, see ground_causes.py
} DTGround;
DTGround dt_ground(DTLens, DTPose, const uint8_t *, DTLens, DTPose, const uint8_t *,
                   DTLens, const float *, double, double, DTVec, double, double, DTRegistration, const int32_t *,
                   DTVec, int, double, const double *, uint8_t *,
                   const uint8_t *, const uint8_t *, int);
#ifdef __cplusplus
}
#endif
