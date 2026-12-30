// Integer pixel centres, axial depth, no backface culling. All buffers belong to Python.
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>

static_assert(sizeof(float) == 4 && sizeof(double) == 8);

namespace {
using Stop = bool (*)();

constexpr double near_z = 0.05;
struct Vertex {
    double x, y, z, u, v;
};

Vertex intersect(Vertex a, Vertex b) {
    const double t = (near_z-a.z)/(b.z-a.z);
    return {a.x+t*(b.x-a.x), a.y+t*(b.y-a.y), near_z,
            a.u+t*(b.u-a.u), a.v+t*(b.v-a.v)};
}

struct Plane {
    double x, y, z;
    double at(double i, double j) const { return x*i+y*j+z; }
    void divide(double d) { x /= d; y /= d; z /= d; }
};

Plane cross(Vertex a, Vertex b) {
    return {a.y*b.z-a.z*b.y, a.z*b.x-a.x*b.z, a.x*b.y-a.y*b.x};
}

struct View {
    int w, h;
    float *depth, *tex;
    const int16_t *holes;
    Stop stop;
    int pixels = 0;

    void triangle(Vertex a, Vertex b, Vertex c) {
        const double ax = a.x/a.z, bx = b.x/b.z, cx = c.x/c.z;
        const double ay = a.y/a.z, by = b.y/b.z, cy = c.y/c.z;
        const double x0 = std::max(0., std::ceil(std::min({ax, bx, cx})));
        const double y0 = std::max(0., std::ceil(std::min({ay, by, cy})));
        const double x1 = std::min(w-1., std::max({ax, bx, cx}));
        const double y1 = std::min(h-1., std::max({ay, by, cy}));
        if (x0 > x1 || y0 > y1) return;

        pixels += (int(x1)-int(x0)+1)*(int(y1)-int(y0)+1);
        // Rows of the inverse homogeneous triangle. Evaluating at (x, y, 1)
        // gives barycentric weights divided by camera Z.
        Plane p = cross(b, c), q = cross(c, a), r = cross(a, b);
        const double det = p.x*a.x+p.y*a.y+p.z*a.z;
        if (std::abs(det) < 1e-9 || !std::isfinite(det)) return;
        p.divide(det);
        q.divide(det);
        r.divide(det);
        for (int y = int(y0); y <= y1; ++y) {
            const auto row = holes ? holes + y*(w+1) : nullptr;
            for (int x = row ? row[int(x0)] : int(x0); x <= x1; x = row ? row[x+1] : x+1) {
                const double i = p.at(x, y), j = q.at(x, y), k = r.at(x, y);
                const double z = i+j+k;
                const int index = y*w+x;
                if (i >= 0 && j >= 0 && k >= 0 && z > depth[index]) {
                    depth[index] = float(z);
                    if (tex) {
                        tex[2*index] = float((i*a.u+j*b.u+k*c.u)/z);
                        tex[2*index+1] = float((i*a.v+j*b.v+k*c.v)/z);
                    }
                }
            }
        }
    }

    template<class T>
    void project(const T *xyz, size_t n, const double *uv, const double *m,
                 const double *eye) {
        for (size_t f = 0; f < n; ++f) {
            if (pixels >= 1000000 || f % 8192 == 0) {
                if (stop()) return;
                pixels = 0;
            }
            Vertex v[3];
            // Reject a face only if all corners are outside a common plane.
            int outside = 31;
            bool clip = false;
            for (int j = 0; j < 3; ++j) {
                const size_t i = 3*f+j;
                const double x = xyz[3*i]-eye[0], y = xyz[3*i+1]-eye[1], z = xyz[3*i+2]-eye[2];
                auto &b = v[j];
                b = {m[0]*x+m[1]*y+m[2]*z, m[3]*x+m[4]*y+m[5]*z,
                   m[6]*x+m[7]*y+m[8]*z, 0, 0};
                outside &= (b.x < 0) | ((b.y < 0) << 1) | ((b.x > (w-1)*b.z) << 2)
                         | ((b.y > (h-1)*b.z) << 3) | ((b.z <= near_z) << 4);
                clip |= b.z < near_z;
            }
            if (outside) continue;
            if (uv) {
                for (int j = 0; j < 3; ++j) {
                    v[j].u = uv[6*f+2*j];
                    v[j].v = uv[6*f+2*j+1];
                }
            }
            if (!clip) {
                triangle(v[0], v[1], v[2]);
                continue;
            }
            // Clipping one triangle at z = 5 cm produces at most a quad.
            Vertex poly[4];
            int count = 0;
            for (int j = 0; j < 3; ++j) {
                const Vertex a = v[(j+2)%3], b = v[j];
                if ((a.z < near_z) != (b.z < near_z)) poly[count++] = intersect(a, b);
                if (b.z >= near_z) poly[count++] = b;
            }
            for (int j = 2; j < count; ++j) triangle(poly[0], poly[j-1], poly[j]);
        }
    }
};
} // namespace

extern "C" void raster(const void *xyz, int stride, size_t n, const double *uv,
                       const double *matrix, const double *eye, int w, int h,
                       float *depth, float *tex, const int16_t *holes, Stop stop) {
    View view{w, h, depth, tex, holes, stop};
    if (stride == 4) view.project(static_cast<const float *>(xyz), n, uv, matrix, eye);
    else view.project(static_cast<const double *>(xyz), n, uv, matrix, eye);
}

// WorldVerse forward warp. Inverse depth is affine on a plane. Use the smaller
// agreeing one-sided slope (minmod) to avoid smearing across a depth jump.
namespace {
float slope(const float *p, int stride) {
    const float l = p[-stride], r = p[stride], a = *p-l, b = r-*p;
    return l > 0 && r > 0 && a*b > 0 ? (std::abs(a) < std::abs(b) ? a : b) : 0;
}

int bound(float x, int size) {
    return x > 0 ? (x < size ? int(x) : size) : 0;
}
} // namespace

extern "C" void splat(int w, int h, const float *m, const float *depth, const float *inv,
                      const unsigned char *image, float least, float *z, unsigned char *rgb,
                      Stop stop) {
    int pixels = 0;
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            const int i = y*w+x;
            if (pixels >= 1000000 || i % 16384 == 0) {
                if (stop()) return;
                pixels = 0;
            }
            if (depth[i] <= 0) continue;
            auto project = [&](int r, float u, float v, float d) {
                return m[r]*u+m[r+1]*v+m[r+2]+m[r+3]*d;
            };
            const float s = project(8, x+.5f, y+.5f, inv[i]), distance = depth[i]*s;
            // s is the depth in the target over the depth in the photo.
            if (!(distance > 0) || s < least) continue;
            float left = std::floor(project(0, x+.5f, y+.5f, inv[i])/s);
            float top = std::floor(project(4, x+.5f, y+.5f, inv[i])/s);
            float right = left+1, bottom = top+1;
            const float du = x && x+1 < w ? slope(inv+i, 1) : 0;
            const float dv = y && y+1 < h ? slope(inv+i, w) : 0;
            // Extend the centre sample to the four projected pixel corners.
            for (int j = 0; j < 4; ++j) {
                const int a = j%2, b = j/2;
                const float d = inv[i]+(a-.5f)*du+(b-.5f)*dv;
                const float scale = project(8, x+a, y+b, d);
                if (scale <= 0) continue;
                const float u = std::ceil(project(0, x+a, y+b, d)/scale-.5f);
                const float v = std::ceil(project(4, x+a, y+b, d)/scale-.5f);
                left = std::min(left, u);
                right = std::max(right, u);
                top = std::min(top, v);
                bottom = std::max(bottom, v);
            }
            const int x0 = bound(left, w), x1 = bound(right, w), y1 = bound(bottom, h);
            if (x0 >= x1) continue;
            const int y0 = bound(top, h);
            pixels += (x1-x0)*std::max(0, y1-y0);
            for (int v = y0; v < y1; ++v) {
                for (int u = x0; u < x1; ++u) {
                    const int k = v*w+u;
                    if (distance <= z[k]) {
                        z[k] = distance;
                        std::copy_n(image+3*i, 3, rgb+3*k);
                    }
                }
            }
        }
    }
}
