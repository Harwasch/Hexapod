#include <metal_stdlib>
using namespace metal;
#include "RoomSlab.h"
// PackedSplat: 12-byte XYZ, RGBA8, six binary16 factors and a common scale.
struct PackedPoint {
    packed_float3 xyz;
    uint rgba;
    half xx, yx, yy, zx, zy, zz;
    float scale;
};
static_assert(sizeof(PackedPoint) == 32, "PackedSplat ABI");

struct SavedGaussian { float4 position, color, axisX, axisY, axisZ; };
struct SavedUniforms { float4x4 view, projection; float4 viewport; };
struct SavedVertex { float4 position [[position]]; float2 local; float4 color; };
vertex SavedVertex savedSplatVertex(uint vid [[vertex_id]], uint instance [[instance_id]],
    device const PackedPoint* splats [[buffer(0)]], device const uint* order [[buffer(1)]],
    constant SavedUniforms& u [[buffer(2)]], constant RoomSlab *cuts [[buffer(3)]],
    device const PackedPoint *tail [[buffer(4)]], constant uint &split [[buffer(5)]]) {
    uint index = order[instance];
    PackedPoint src = index < split ? splats[index] : tail[index - split];
    SavedGaussian g;
    g.position = float4(float3(src.xyz), 1);
    g.color = float4(as_type<uchar4>(src.rgba)) / 255.0f;
    g.axisX = float4(src.xx, src.yx, src.zx, 0) * src.scale;
    g.axisY = float4(0, src.yy, src.zy, 0) * src.scale;
    g.axisZ = float4(0, 0, src.zz, 0) * src.scale;
    float4 p = u.view * g.position;
    float4 clip = u.projection * p;
    SavedVertex out;
    out.color = g.color;
    float2 corners[4] = {float2(-1,-1),float2(1,-1),float2(-1,1),float2(1,1)};
    out.local = corners[vid] * 3.0;
    if (p.z >= -0.03 || clip.w <= 0) { out.position = float4(2,2,2,1); out.color = 0; return out; }
    for (uint i=0; i<uint(u.viewport.w); ++i) {
        if (insideCut(g.position.xyz, cuts[i])) {
            out.position = float4(2,2,2,1); out.color = 0; return out;
        }
    }
    float2 center = clip.xy / clip.w;
    float2 axes[3];
    float4 worldAxes[3] = {g.axisX,g.axisY,g.axisZ};
    for (uint i=0; i<3; ++i) {
        float4 a = u.projection * u.view * worldAxes[i];
        axes[i] = (a.xy * clip.w - clip.xy * a.w) / (clip.w * clip.w);
        axes[i] *= u.viewport.xy * 0.5;
    }
    float xx = 0.3, yy = 0.3, xy = 0;
    for (uint i=0; i<3; ++i) { xx += axes[i].x*axes[i].x; yy += axes[i].y*axes[i].y; xy += axes[i].x*axes[i].y; }
    float middle = 0.5*(xx+yy);
    float delta = sqrt(max(0.0, 0.25*(xx-yy)*(xx-yy)+xy*xy));
    float2 major = abs(xy)>0.00001 ? normalize(float2(xy,middle+delta-xx)) : (xx>=yy ? float2(1,0) : float2(0,1));
    float2 minor = float2(-major.y,major.x);
    float2 offset = major * sqrt(max(0.3,middle+delta)) * out.local.x;
    offset += minor * sqrt(max(0.3,middle-delta)) * out.local.y;
    // Bound pathological near-camera splats without changing the exported result.
    offset = clamp(offset, -u.viewport.xy, u.viewport.xy);
    float2 ndc = center + offset * 2.0 / u.viewport.xy;
    out.position = float4(ndc * clip.w, clip.z, clip.w);
    out.color.a *= u.viewport.z;
    return out;
}
fragment float4 savedSplatFragment(SavedVertex in [[stage_in]]) {
    float a = in.color.a * exp(-0.5 * dot(in.local,in.local));
    if (a < 0.0039) discard_fragment();
    return float4(in.color.rgb*a,a);
}

// Camera looks down -Z. Ascending signed view Z is back to front.
// Omit the constant translation so a large offset cannot collapse depth ties.
kernel void splatDepth(device const PackedPoint *points [[buffer(0)]],
    device uint2 *pairs [[buffer(1)]], constant uint4 &s [[buffer(2)]],
    constant float4 &back [[buffer(3)]], device const PackedPoint *tail [[buffer(4)]],
    uint i [[thread_position_in_grid]]) {
    if (i >= s.x) return;
    float3 p = i < s.w ? float3(points[i].xyz) : float3(tail[i - s.w].xyz);
    float z = dot(p, back.xyz);
    uint bits = z == 0 ? 0u : as_type<uint>(z);
    pairs[i] = uint2(bits ^ ((bits >> 31) ? 0xffffffffu : 0x80000000u), i);
}

// Each 256-record group has eight ordered SIMD groups. Invalid lanes of
// the final tile participate in all collectives but have no digit.
kernel void splatHistogram(device const uint2 *pairs [[buffer(0)]],
    constant uint4 &s [[buffer(2)]], device uint *offsets [[buffer(3)]],
    uint group [[threadgroup_position_in_grid]], uint warp [[simdgroup_index_in_threadgroup]],
    uint lane [[thread_index_in_simdgroup]]) {
    threadgroup uint counts[8][16];
    uint i = group * 256 + warp * 32 + lane;
    uint digit = i < s.x ? (pairs[i].x >> s.z) & 15u : 16u;
    for (uint d = 0; d < 16; ++d) {
        uint n = simd_sum(uint(digit == d));
        if (!lane) counts[warp][d] = n;
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (!warp && lane < 16) {
        uint n = 0;
        for (uint w = 0; w < 8; ++w) n += counts[w][lane];
        offsets[lane * s.y + group] = n;
    }
}

// One group per digit scans the group counts in tiles. The trailing 16
// words are the digit totals, used to compute each bucket's global base.
kernel void splatPrefix(constant uint4 &s [[buffer(2)]], device uint *offsets [[buffer(3)]],
    uint digit [[threadgroup_position_in_grid]], uint warp [[simdgroup_index_in_threadgroup]],
    uint lane [[thread_index_in_simdgroup]]) {
    threadgroup uint sums[8];
    uint carry = 0;
    for (uint tile = 0; tile < s.y; tile += 256) {
        uint i = tile + warp * 32 + lane;
        uint j = digit * s.y + i;
        uint n = i < s.y ? offsets[j] : 0;
        uint before = simd_prefix_exclusive_sum(n);
        if (lane == 31) sums[warp] = before + n;
        threadgroup_barrier(mem_flags::mem_threadgroup);
        uint base = carry;
        for (uint w = 0; w < 8; ++w) {
            if (w < warp) base += sums[w];
            carry += sums[w];
        }
        if (i < s.y) offsets[j] = base + before;
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    if (!warp && !lane) offsets[16 * s.y + digit] = carry;
}

kernel void splatScatter(device const uint2 *pairs [[buffer(0)]],
    device uint2 *next [[buffer(1)]], constant uint4 &s [[buffer(2)]],
    device const uint *offsets [[buffer(3)]], device uint *order [[buffer(4)]],
    uint group [[threadgroup_position_in_grid]], uint warp [[simdgroup_index_in_threadgroup]],
    uint lane [[thread_index_in_simdgroup]]) {
    threadgroup uint counts[8][16];
    threadgroup uint bases[16];
    uint i = group * 256 + warp * 32 + lane;
    uint2 item = i < s.x ? pairs[i] : uint2(0);
    uint digit = i < s.x ? (item.x >> s.z) & 15u : 16u;
    if (!warp) {
        uint total = lane < 16 ? offsets[16 * s.y + lane] : 0;
        uint base = simd_prefix_exclusive_sum(total);
        if (lane < 16) bases[lane] = base + offsets[lane * s.y + group];
    }
    // Stable rank = earlier groups + earlier SIMD groups + earlier lanes.
    uint rank = 0;
    for (uint d = 0; d < 16; ++d) {
        uint hit = uint(digit == d);
        uint earlier = simd_prefix_exclusive_sum(hit);
        if (lane == 31) counts[warp][d] = earlier + hit;
        if (hit) rank = earlier;
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (i >= s.x) return;
    for (uint w = 0; w < warp; ++w) rank += counts[w][digit];
    uint dest = bases[digit] + rank;
    if (s.z == 28) order[dest] = item.y;
    else next[dest] = item;
}
