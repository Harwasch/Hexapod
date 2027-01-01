#include "COptics.h"
#include <algorithm>
#include <cmath>

// Voxel traversal of every optical ray, in lattice coordinates. No world
// geometry here. Zero depth makes no assertion, even about the foreground.
int ceilingRays(const float *z, int w, int h, const double *basis,
                uint8_t *grid, int32_t *changed, int capacity) {
  int count = 0;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      double depth = z[y * w + x];
      if (!(depth > 0 && depth < 1e4)) continue;
      int k[3], step[3], last[3];
      double next[3], interval[3];
      for (int i = 0; i < 3; ++i) {
        double a = basis[i];
        double d = depth * (basis[3+i] + x * basis[6+i] + y * basis[9+i]);
        k[i] = int(std::floor(a));
        last[i] = int(std::floor(a + d));
        step[i] = d < 0 ? -1 : 1;
        interval[i] = d == 0 ? INFINITY : 1 / std::abs(d);
        next[i] = d == 0 ? INFINITY : (k[i] + (d > 0) - a) / d;
      }
      while (unsigned(k[0]+64) < 128 && unsigned(k[1]+64) < 128 && unsigned(k[2]+64) < 128) {
        int index = (k[0]+64)*16384 + (k[1]+64)*128 + k[2]+64;
        bool hit = k[0] == last[0] && k[1] == last[1] && k[2] == last[2];
        uint8_t vote = hit ? 2 : 1;
        if (grid[index] < vote) {
          if (count == capacity) return -1;
          grid[index] = vote;
          changed[count++] = index;
        }
        if (hit) break;
        double t = std::min({next[0], next[1], next[2]});
        if (t > 1) break;
        for (int i = 0; i < 3; ++i) {
          if (next[i] == t) {
            k[i] += step[i];
            next[i] += interval[i];
          }
        }
      }
    }
  }
  return count;
}
