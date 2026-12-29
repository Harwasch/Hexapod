// Sparse projective TSDF and surface nets. No Python ABI or third-party headers.
// One writer, including drain. All coordinates, including negative ones, use floor.
#include <algorithm>
#include <array>
#include <bitset>
#include <cmath>
#include <memory>
#include <cstdint>
#include <deque>
#include <unordered_map>
#include <vector>

static_assert(sizeof(float) == 4 && sizeof(int) == 4);

namespace {
constexpr int side = 6;  // packet edge in cells, independent of storage layout
// Python allocates the output buffers from these two upper bounds.
static_assert((side + 1)*(side + 1)*(side + 1) <= 343);
static_assert(6*side*side*side <= 1296);
constexpr int halo = side + 2;
constexpr int stride[] = {1, halo, halo * halo};
using Key = std::array<int, 3>;
using Point = std::array<float, 3>;

struct Hash {
    size_t operator()(Key p) const {
        return p[0] * 73856093u ^ p[1] * 19349663u ^ p[2] * 83492791u;
    }
};

int divide(int i, int b) { return i >= 0 ? i / b : -1 - (-1 - i) / b; }

template<class F>
void each(Key lo, Key hi, F f) {
    for (int z = lo[2]; z <= hi[2]; ++z)
        for (int y = lo[1]; y <= hi[1]; ++y)
            for (int x = lo[0]; x <= hi[0]; ++x) f(Key{x, y, z});
}

constexpr int8_t cleared = -128;
struct Sample {
    float sdf = 0, weight = 0;
    // Zero means unknown. Show two units of evidence and keep the display
    // value until the accumulated field moves by 1/8 voxel. This prevents
    // sub-pixel jitter from retransmitting every packet on a flat wall.
    int16_t display = 0;
    bool trusted : 1;
    bool through : 1;
    // Spare byte. A confirmed hole gets a fallback, in 1/32 voxels. Its
    // first depth hit replaces the phone distance immediately, even before
    // normal publication weight. Never feed this back into sdf or weight.
    int8_t fill = 0;

    Sample() : trusted(false), through(false) {}

    bool assisted() const { return fill && fill != cleared; }

    void use_depth() {
        int level = int(std::round(sdf * 32));
        fill = int8_t(level ? level : 1);
    }

    int value() const {
        return display ? display : (assisted() ? 8*fill : 0);
    }

    void refresh() {
        if (weight < 2) {
            display = 0;
            return;
        }
        if (display && std::abs(sdf * 256 - display) < 32) return;
        int level = int(std::round(sdf * 16)) * 16;
        display = level ? level : 1;
    }
};

static_assert(sizeof(Sample) == 12); // keep the depth-only volume capacity

struct Probe {
    uint32_t stamp;
    int8_t level;
    uint8_t distance;

    bool repeat(uint32_t now, float offset, float dist) {
        // Only differences within a scan matter. Keep the nearest face
        // from one send interval, never count an old or duplicate packet.
        uint32_t age = now - stamp;
        if (level && age > UINT32_MAX/2) return false;
        int value = int(std::round(offset*32));
        if (!value) value = 1;
        uint8_t range = uint8_t(dist*255);
        if (level && age < 100) {
            if (range < distance) {
                distance = range;
                level = int8_t(value);
            }
            return false;
        }
        // Many seconds can pass before a busy phone revisits this column.
        bool match = level && age <= 120000 && std::abs(value-level) <= 24;
        *this = {now, int8_t(value), range};
        return match;
    }
};

struct Brick {
    std::vector<Probe> probes;
    std::vector<Sample> samples;
};

// Edge identity is independent of vertex motion. Store topology only for
// occupied packets. Each bit names one of the three outgoing edges at q.
using Mask = std::bitset<3*side*side*side>;
int slot(Key q, int d) { return 3*(q[0]+side*(q[1]+side*q[2]))+d; }
struct Topology {
    Mask active, visible, check;
};

struct State {
    std::unique_ptr<Topology> net;
    uint64_t signature = 0;
    bool dirty = false;
};

// A quad is owned by the lower endpoint of its positive-axis edge. The
// four incident cells use the same global samples and arithmetic on both
// sides of any packet boundary. Incident cells with unknown corners veto a quad.
struct Net {
    int field[halo*halo*halo]{};
    int ids[halo*halo*halo]{}; // 0 unvisited, -1 unusable, otherwise 1-based
    int nv = 0, nt = 0;
    float *vertices;
    uint16_t *faces;

    int vertex(int at, Key cell, float scale) {
        int &id = ids[at];
        if (id) return id;
        Point sum{};
        int n = 0;
        for (int i = 0; i < 8; ++i) {
            int p = at + (i&1) + ((i>>1)&1)*halo + (i>>2)*halo*halo;
            int a = field[p];
            if (!a) return id = -1;
            for (int d = 0; d < 3; ++d) {
                if (i & (1<<d)) continue;
                int b = field[p + stride[d]];
                if (!b || (a < 0) == (b < 0)) continue;
                for (int j = 0; j < 3; ++j) sum[j] += (i>>j)&1;
                sum[d] += float(a) / (a-b);
                ++n;
            }
        }
        if (!n) return id = -1;
        for (int j = 0; j < 3; ++j)
            vertices[3*nv+j] = (cell[j] + sum[j]/n) * scale;
        return id = ++nv;
    }

    void mesh(Key origin, float scale, Mask &active, const Mask *visible = nullptr) {
        each({0, 0, 0}, {side-1, side-1, side-1}, [&](Key q) {
            int p = q[0]+1 + halo*(q[1]+1 + halo*(q[2]+1));
            int a = field[p];
            if (!a) return;
            for (int d = 0; d < 3; ++d) {
                int b = field[p+stride[d]];
                if (!b || (a < 0) == (b < 0)) continue;
                int id = slot(q, d);
                if (visible && !visible->test(id)) continue;
                int u = (d+1)%3, v = (d+2)%3;
                if (a > 0) std::swap(u, v);
                int ids4[4];
                Key cell = {origin[0]+q[0], origin[1]+q[1], origin[2]+q[2]};
                ids4[0] = vertex(p, cell, scale);
                cell[u]--;
                ids4[1] = vertex(p-stride[u], cell, scale);
                cell[v]--;
                ids4[2] = vertex(p-stride[u]-stride[v], cell, scale);
                cell[u]++;
                ids4[3] = vertex(p-stride[v], cell, scale);
                if (*std::min_element(ids4, ids4+4) < 0) continue;
                active.set(id);
                for (int i : {0, 1, 2, 0, 2, 3}) faces[nt++] = ids4[i]-1;
            }
        });
    }
};

// Fingerprint only published geometry, to avoid retransmitting unchanged planes.
uint64_t fingerprint(const unsigned char *p, size_t n, uint64_t h) {
    for (size_t i = 0; i < n; ++i) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}

struct Volume {
    float voxel;
    int block;
    size_t capacity, patch_limit, patches = 0;
    std::unordered_map<Key, Brick, Hash> bricks;
    std::unordered_map<Key, State, Hash> packets;
    std::deque<Key> pending;
    bool needs_filter = false;

    Volume(float s, int b) : voxel(s), block(b) {
        // 1 GiB samples; also cap the conservative number of packet records
        // (including the halo touched by each brick) at two million.
        size_t span = (b + 2 + 2*(side-1)) / side;
        // Lazy candidate storage, capped separately. Mesh cannot consume
        // a brick allocation or displace depth, even at capacity.
        patch_limit = (96UL<<20)/(sizeof(Probe)*b*b*b);
        capacity = std::min((1UL<<30)/(sizeof(Sample)*b*b*b), 2000000UL/(span*span*span));
    }

    void enqueue(Key key, State &s) {
        if (!s.dirty) {
            pending.push_back(key);
            s.dirty = true;
        }
    }

    void changed(Key lo, Key hi) {
        needs_filter = true;
        for (int d = 0; d < 3; ++d) {
            lo[d] = divide(lo[d]-1, side);
            hi[d] = divide(hi[d]+1, side);
        }
        each(lo, hi, [&](Key key) { enqueue(key, packets[key]); });
    }

    Brick *lookup(Key p, int &index) {
        int b = block;
        Key key{divide(p[0], b), divide(p[1], b), divide(p[2], b)};
        auto it = bricks.find(key);
        if (it == bricks.end() || it->second.samples.empty()) return nullptr;
        index = p[0]-key[0]*b + b*(p[1]-key[1]*b + b*(p[2]-key[2]*b));
        return &it->second;
    }

    Sample *at(Key p) {
        int index;
        Brick *brick = lookup(p, index);
        return brick ? &brick->samples[index] : nullptr;
    }

    // ARKit is Y-up. Look for the upward slope of the measured distance
    // field at this height. Only depth votes count, never earlier fill.
    // Accept a one-cell rim, or a gap bounded on six of eight sides with
    // high confidence on at least two. Search out to one sent block.
    bool supported(Key q, float &offset) {
        int sides = 0, trusted = 0, nearest = 3;
        float sum = 0;
        int count = 0;
        for (int z = -1; z <= 1; ++z) for (int x = -1; x <= 1; ++x) {
            if (!x && !z) continue;
            bool found = false;
            for (int i = 1; i <= 2*side; ++i) {
                Key p{q[0]+x*i, q[1], q[2]+z*i};
                const Sample *s = at(p);
                if (!s || s->weight < .125f) continue;
                int step = s->sdf > 0 ? -1 : 1;
                p[1] += step;
                const Sample *r = at(p);
                if (!r || !r->weight) continue;
                float slope = (r->sdf-s->sdf)*step;
                if (slope < .65f) continue;
                if (!found) ++sides;
                found = true;
                if (!s->trusted) continue;
                ++trusted;
                if (i <= 2 && i <= nearest && s->display && r->display && r->trusted) {
                    if (nearest > i) {
                        nearest = i;
                        count = 0;
                        sum = 0;
                    }
                    sum += std::clamp(s->sdf/slope, -2.f, 2.f);
                    ++count;
                }
                break;
            }
        }
        // Ease the last two columns into the rim. Depth vertices are fixed.
        if (count) offset += (sum/count-offset)*((3-nearest)/3.f);
        return nearest == 1 || (sides >= 6 && trusted >= 2);
    }

    void column(Key q, uint32_t stamp, float offset, float dist) {
        int j;
        Brick *brick = lookup(q, j);
        if (!brick || brick->samples[j].fill || brick->samples[j].display) return;
        if (brick->probes.empty()) {
            if (patches >= patch_limit) return;
            brick->probes.resize(block*block*block);
            ++patches;
        }
        if (!brick->probes[j].repeat(stamp, offset, dist) || !supported(q, offset)) return;
        // Give the crossing the same three-voxel band as depth, so a
        // first hit can take over in an adjacent cell without a blank
        // frame. Existing samples keep their own distances, even weak ones.
        for (int dy = -3; dy <= 3; ++dy) {
            Key p{q[0], q[1]+dy, q[2]};
            Sample *s = at(p);
            if (!s || s->fill || s->display) continue;
            if (s->weight) {
                s->use_depth();
            } else {
                int value = int(std::round((offset+dy)*32));
                s->fill = int8_t(std::clamp(value ? value : 1, -127, 127));
            }
            changed(p, p);
        }
    }

    // Only upward faces (floor and seating). Project each small face
    // onto nearby grid columns. A one-voxel footprint keeps work bounded
    // regardless of the coordinates sent. Never store triangles or ids.
    void fill(uint64_t ms, const float *faces, int count) {
        for (int i = 0; i < count; ++i, faces += 9) {
            Point center, a, c, normal;
            for (int d = 0; d < 3; ++d) {
                center[d] = (faces[d]+faces[3+d]+faces[6+d])/(3*voxel);
                a[d] = (faces[3+d]-faces[d])/voxel;
                c[d] = (faces[6+d]-faces[d])/voxel;
            }
            float length2 = 0, size = 0;
            for (int d = 0; d < 3; ++d) {
                int u = (d+1)%3, v = (d+2)%3;
                normal[d] = a[u]*c[v]-a[v]*c[u];
                length2 += normal[d]*normal[d];
                size += a[d]*a[d]+c[d]*c[d];
            }
            if (length2 < 1e-8f || size > 16 || normal[1] < .5f*std::sqrt(length2)) continue;
            Key lo{int(std::ceil(center[0]-1)), 0, int(std::ceil(center[2]-1))};
            Key hi{int(std::floor(center[0]+1)), 0, int(std::floor(center[2]+1))};
            each(lo, hi, [&](Key q) {
                float x = q[0]-center[0], z = q[2]-center[2];
                float dist = x*x + z*z;
                if (dist > 1) return;
                float height = center[1] - (x*normal[0] + z*normal[2])/normal[1];
                q[1] = int(std::round(height));
                column(q, uint32_t(ms), q[1]-height, dist);
            });
        }
    }

    void integrate(const float *camera, const float *depth, const float *strength,
                   int w, int h, float weight) {
        // camera contains scene origin, then scene directions right, down,
        // forward and pixel intrinsics. TSDF units are voxels along optical Z.
        const float *r = camera + 3;
        float fx = camera[12], fy = camera[13], cx = camera[14], cy = camera[15];
        constexpr float band = 3;
        int b = block;
        // Only allocate near hits. Enclose the pixel footprint and its TSDF
        // band, including rays at the edge of the field of view.
        for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
            float z = depth[y*w+x];
            if (!z) continue;
            Key lo, hi;
            for (int d = 0; d < 3; ++d) {
                float ray = r[d+6] + r[d]*(x+.5f-cx)/fx + r[d+3]*(y+.5f-cy)/fy;
                float center = (camera[d]+z*ray)/voxel;
                float pad = band*std::abs(ray) + (z/voxel+band)*
                    (std::abs(r[d])/fx + std::abs(r[d+3])/fy)*.5f;
                lo[d] = int(std::floor((center-pad)/b));
                hi[d] = int(std::floor((center+pad)/b));
            }
            each(lo, hi, [&](Key key) {
                if (bricks.size() < capacity) bricks.try_emplace(key);
            });
        }
        // Test existing bricks too: an old foreground may be arbitrarily
        // far in front of today's hit. Reject spheres outside the frustum.
        float radius = voxel*b*.867f;
        float far_z = *std::max_element(depth, depth+w*h) + band*voxel;
        for (auto &[key, brick] : bricks) {
            Point base{}, center{};
            Key low{}, high{}, origin{};
            for (int d = 0; d < 3; ++d) {
                origin[d] = key[d]*b;
                low[d] = origin[d]+b;
                high[d] = origin[d]-1;
            }
            for (int i = 0; i < 3; ++i) for (int d = 0; d < 3; ++d) {
                float t = origin[d]*voxel-camera[d];
                base[i] += r[3*i+d]*t;
                center[i] += r[3*i+d]*(t + .5f*b*voxel);
            }
            float zmax = center[2]+radius;
            if (zmax <= 0 || center[2]-radius > far_z ||
                center[0]+radius < -cx*zmax/fx || center[0]-radius > (w-cx)*zmax/fx ||
                center[1]+radius < -cy*zmax/fy || center[1]-radius > (h-cy)*zmax/fy)
                continue;
            auto &data = brick.samples;
            if (data.empty()) data.resize(b*b*b);
            for (int k = 0; k < b; ++k) for (int j = 0; j < b; ++j) {
                Point start;
                for (int d = 0; d < 3; ++d)
                    start[d] = base[d]+voxel*(k*r[3*d+2]+j*r[3*d+1]);
                for (int i = 0; i < b; ++i) {
                    float x = i*voxel;
                    float z = start[2]+x*r[6];
                    if (z <= 0 || z > far_z) continue;
                    float u = (start[0]+x*r[0])*fx/z + cx-.5f;
                    float v = (start[1]+x*r[3])*fy/z + cy-.5f;
                    if (!(u >= 0 && v >= 0 && u < w-1 && v < h-1)) continue;
                    int a = int(u), c = int(v);
                    const float *p = depth+c*w+a;
                    u -= a;
                    v -= c;
                    // Keep the last half-pixel of valid support on thin objects.
                    // Never interpolate across an invalid/missing tap.
                    int nearest = (u >= .5f) + w*(v >= .5f);
                    float hit = p[nearest];
                    if (!hit) continue;
                    const float *gains = strength+c*w+a;
                    float gain = gains[nearest];
                    bool trusted = gain == 1;
                    if (p[0] && p[1] && p[w] && p[w+1] &&
                        (gains[0] == 1) == trusted && (gains[1] == 1) == trusted &&
                        (gains[w] == 1) == trusted && (gains[w+1] == 1) == trusted) {
                        hit = (1-v)*(p[0]+u*(p[1]-p[0])) + v*(p[w]+u*(p[w+1]-p[w]));
                    }
                    float sdf = (hit-z)/voxel;
                    if (sdf < -band) continue;
                    Sample &s = data[(k*b+j)*b+i];
                    if (s.trusted && !trusted) continue;
                    float vote = trusted ? weight : std::min(.49f, weight*gain);
                    bool replacing = s.assisted();
                    int before = s.value();
                    if (sdf > band) {
                        // Require the viewer's clear line of sight for phone
                        // evidence (bench/rebuild.py). Remember it even when
                        // a delayed batch is on its way. Provisional rays
                        // must see through twice without an intervening hit.
                        bool past = sdf*voxel > std::max(.15f, .08f*z);
                        bool clear = past && (trusted || s.through);
                        s.through = past;
                        if (clear) s.fill = cleared;
                        if (!s.weight && !(replacing && clear)) continue;
                        float carve = trusted ? 2*weight : .5f*vote;
                        s.weight = trusted && !s.trusted ? 0 : std::max(0.f, s.weight-carve);
                    } else if (!trusted && s.weight && std::abs(sdf-s.sdf) * voxel > .05f) {
                        // Inconsistent looks cancel instead of building a midpoint.
                        s.weight = std::max(0.f, s.weight-vote);
                    } else {
                        if (trusted && !s.trusted) s.weight = 0;
                        s.sdf += (sdf-s.sdf)*(vote/(s.weight+vote));
                        s.weight = std::min(8.f, s.weight+vote);
                    }
                    if (sdf <= band) {
                        s.through = false;
                        // A real hit after free space has its own distance.
                        if (s.weight && s.fill == cleared) s.fill = 0;
                        if (replacing && s.weight) s.use_depth();
                    }
                    // Cancellation must not let the phone overwrite a
                    // previous hit. Keep its last measured fallback if any.
                    if (!s.weight && !replacing) s.fill = cleared;
                    s.trusted = trusted && s.weight > 0;
                    s.refresh();
                    if (before == s.value()) continue;
                    Key q{origin[0]+i, origin[1]+j, origin[2]+k};
                    for (int d = 0; d < 3; ++d) {
                        low[d] = std::min(low[d], q[d]);
                        high[d] = std::max(high[d], q[d]);
                    }
                }
            }
            if (low[0] <= high[0]) changed(low, high);
        }
    }

    Mask mesh(Key key, Net &net, const Mask *visible = nullptr) {
        Key lo, hi, origin;
        for (int d = 0; d < 3; ++d) {
            origin[d] = key[d]*side;
            lo[d] = divide(origin[d]-1, block);
            hi[d] = divide(origin[d]+side, block);
        }
        bool pos = false, neg = false;
        each(lo, hi, [&](Key brick) {
            auto it = bricks.find(brick);
            if (it == bricks.end() || it->second.samples.empty()) return;
            Key offset, begin, end;
            for (int d = 0; d < 3; ++d) {
                offset[d] = origin[d]-1-brick[d]*block;
                begin[d] = std::max(0, -offset[d]);
                end[d] = std::min(halo-1, block-1-offset[d]);
            }
            each(begin, end, [&](Key q) {
                int i = q[0]+offset[0]+block*(q[1]+offset[1]+block*(q[2]+offset[2]));
                int value = it->second.samples[i].value();
                net.field[q[0]+halo*(q[1]+halo*q[2])] = value;
                pos |= value > 0;
                neg |= value < 0;
            });
        });
        Mask active;
        if (pos && neg) net.mesh(origin, voxel, active, visible);
        return active;
    }

    struct Edge {
        Key key;
        int id;
        State *state;
        bool operator==(const Edge &e) const { return state == e.state && id == e.id; }
    };

    // Quads meet iff they share a surface-net cell. Visit the twelve edges
    // of each of our four cells, using the owner even across negative seams.
    template<class F>
    void neighbors(Edge e, F visit) {
        int d = e.id%3, i = e.id/3;
        Key q{i%side, i/side%side, i/(side*side)};
        for (int c = 0; c < 4; ++c) {
            Key cell = q;
            cell[(d+1)%3] -= c&1;
            cell[(d+2)%3] -= c>>1;
            for (int axis = 0; axis < 3; ++axis) for (int k = 0; k < 4; ++k) {
                Key point = cell, owner = e.key;
                point[(axis+1)%3] += k&1;
                point[(axis+2)%3] += k>>1;
                for (int j = 0; j < 3; ++j) {
                    if (point[j] < 0) { point[j] += side; --owner[j]; }
                    if (point[j] >= side) { point[j] -= side; ++owner[j]; }
                }
                State *s = e.state;
                if (owner != e.key) {
                    auto it = packets.find(owner);
                    if (it == packets.end()) continue;
                    s = &it->second;
                }
                int id = slot(point, axis);
                if (s->net && s->net->active[id] && !visit(Edge{owner, id, s})) return;
            }
        }
    }

    void filter(float *vertices, uint16_t *faces) {
        // Freeze topology before the first packet, even on a one-key drain.
        // Only additions and neighbors of removals can join or split pieces.
        std::vector<Key> seeds;
        auto schedule = [&](Edge e) {
            Mask &check = e.state->net->check;
            if (check.none()) seeds.push_back(e.key);
            check.set(e.id);
        };
        std::vector<std::pair<Key, Mask>> removed;
        for (Key key : pending) {
            State &s = packets.at(key);
            Net net{};
            net.vertices = vertices;
            net.faces = faces;
            Mask active = mesh(key, net);
            if (!s.net && active.none()) continue;
            if (!s.net) s.net = std::make_unique<Topology>();
            Mask diff = active ^ s.net->active;
            if (diff.none()) continue;
            if ((diff & ~active).any()) removed.emplace_back(key, diff & ~active);
            s.net->active = active;
            s.net->visible &= active;
            s.net->check = diff & active;
            if (s.net->check.any()) seeds.push_back(key);
            if (active.none()) s.net.reset();
        }
        for (auto &[key, gone] : removed) {
            State &s = packets.at(key);
            for (int i = 0; i < int(gone.size()); ++i) {
                if (!gone[i]) continue;
                neighbors({key, i, &s}, [&](Edge n) {
                    schedule(n);
                    return true;
                });
            }
        }

        // Stop searching at admission size. A previously shown piece can
        // shrink to half that size before it disappears. When a piece grows,
        // propagate admission to hidden tails beyond the bounded search too.
        constexpr int admit = 12, retain = 6;
        while (!seeds.empty()) {
            Key key = seeds.back();
            State &s = packets.at(key);
            Mask &check = s.net->check;
            if (check.none()) {
                seeds.pop_back();
                continue;
            }
            int id = 0;
            while (!check[id]) ++id;
            std::array<Edge, admit> group;
            group[0] = {key, id, &s};
            int size = 1;
            for (int i = 0; i < size && size < admit; ++i) {
                neighbors(group[i], [&](Edge n) {
                    if (std::find(group.begin(), group.begin()+size, n) == group.begin()+size)
                        group[size++] = n;
                    return size < admit;
                });
            }
            bool show = size >= admit || (size >= retain &&
                std::any_of(group.begin(), group.begin()+size,
                            [](Edge e) { return e.state->net->visible[e.id]; }));
            for (int i = 0; i < size; ++i) {
                Edge e = group[i];
                e.state->net->check.reset(e.id);
                if (e.state->net->visible[e.id] == show) continue;
                e.state->net->visible[e.id] = show;
                enqueue(e.key, *e.state);
                if (show && size == admit) neighbors(e, [&](Edge n) {
                    if (!n.state->net->visible[n.id]) schedule(n);
                    return true;
                });
            }
        }
        needs_filter = false;
    }

    bool next(int *info, float *vertices, uint16_t *faces) {
        if (needs_filter) filter(vertices, faces);
        while (!pending.empty()) {
            Key key = pending.front();
            pending.pop_front();
            State &state = packets.at(key);
            state.dirty = false;
            Net net{};
            net.vertices = vertices;
            net.faces = faces;
            if (state.net && state.net->visible.any()) mesh(key, net, &state.net->visible);
            uint64_t sig = 0;
            if (net.nt) {
                sig = fingerprint((unsigned char*)vertices, 12*net.nv, 14695981039346656037ULL);
                sig = fingerprint((unsigned char*)faces, 2*net.nt, sig) | 1;
            }
            if (state.signature == sig) continue;
            state.signature = sig;
            std::copy(key.begin(), key.end(), info);
            info[3] = net.nt ? net.nv : 0;
            info[4] = net.nt/3;
            return true;
        }
        return false;
    }
};
} // namespace

extern "C" {
Volume *create_volume(float s, int b) noexcept {
    try { return new Volume(s, b); } catch (...) { return nullptr; }
}
void destroy_volume(Volume *v) { delete v; }
int integrate_volume(Volume *v, float *camera, float *depth, float *strength,
                     int w, int h, float weight) noexcept {
    try {
        v->integrate(camera, depth, strength, w, h, weight);
        return v->bricks.size() == v->capacity;
    } catch (...) { return -1; }
}
int fill_volume(Volume *v, uint64_t stamp, const float *faces, int count) noexcept {
    try { v->fill(stamp, faces, count); return 0; } catch (...) { return -1; }
}
int next_mesh(Volume *v, int *info, float *vertices, uint16_t *faces) noexcept {
    try { return v->next(info, vertices, faces); } catch (...) { return -1; }
}
}
