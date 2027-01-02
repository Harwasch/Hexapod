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
  double altitude, pitch, gimbal, yaw;
  DTPose hint;
  int hasHint, grounded, landing;
  double received;
  uint64_t order;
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
  // Radians. The largest rotation error at the exposure, or infinity.
  double turn;
  // What smoothing added to the position, and how far the scatter of the
  // points can put the rest of it off, from one picture to the next.
  DTVec smoothed;
  double scatter;
} DTResult;
typedef struct {
  int keyframes, landmarks, loops, bearings, metric, anchored;
  double path, sigma, speedScale;
  DTVec bias;
  int depthReason;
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
double dt_floor(const DTState *);
// How far to trust a view that did not move since the one before. Fixes
// after `suspect` may all repeat it. In the meantime the drone can have
// gone `hidden` metres and be moving at `speed` m/s.
typedef struct {
  double suspect, hidden, speed;
} DTStill;
DTStill dt_still(const DTState *, double);
int dt_confirming(const DTState *);
// Where one recent picture alone places the airframe, searched for over the
// whole phone scan. The pose has the rotation of the camera. Call once after
// each picture. Invalid while the running position itself rests on a search.
typedef struct {
  int valid;
  DTPose pose;
  double horizontal, vertical, time;
  uint64_t id;
} DTPlace;
DTPlace dt_place(DTState *, DTLens, const uint8_t *, double, DTVec);
void dt_commit(DTState *, double, double, int);
double dt_projected_bound(const DTState *, double, double);
void dt_drop_bridge(DTState *, double);
int dt_rotation(DTLens, const uint8_t *, const uint8_t *, double, double, double);
typedef struct {
  DTVec point, origin;
  double minimum, maximum, quality, sigma;
  int fixed;
} DTLandmark;
int dt_forecast(const DTState *, DTPose, DTLens, DTLandmark *, int, int *, int *);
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
#ifdef __cplusplus
}
#endif
