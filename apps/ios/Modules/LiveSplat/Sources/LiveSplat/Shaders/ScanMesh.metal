#include <metal_stdlib>
using namespace metal;
#include "ScanRGB.h"

struct CoverageUniforms { float4 timing; uint4 grid; };
struct TintUniforms { uint mask; float wash; };

// Same signed floor, wrapping products and linear probing as ScanCoverage.
// The immutable table contains only cells which finished their dwell in Swift.
inline float scanOpacity(float3 world, CoverageUniforms style, device const int4 *cells,
                         thread uint &slot, float missing) {
    int3 key = int3(floor(world * style.timing.z));
    uint3 bits = as_type<uint3>(key) * style.grid.yzw;
    slot = (bits.x ^ bits.y ^ bits.z) & style.grid.x;
    for (uint n = 0; n <= style.grid.x; ++n) {
        int4 entry = cells[slot];
        if (entry.w == 0) break;
        if (all(entry.xyz == key)) {
            float age = style.timing.x - as_type<float>(entry.w);
            float t = saturate(age / style.timing.y);
            return 1 - t * t * (3 - 2 * t);
        }
        slot = (slot + 1) & style.grid.x;
    }
    return missing;
}

kernel void scanCoverageMask(device const int4 *cells [[buffer(0)]],
    constant CoverageUniforms &style [[buffer(1)]], constant float4x4 &world [[buffer(2)]],
    constant float4 &k [[buffer(3)]], device const uint *pending [[buffer(4)]],
    device const int4 *fades [[buffer(5)]], constant TintUniforms &tint [[buffer(6)]],
    texture2d<float, access::read> depth [[texture(0)]],
    texture2d<float, access::write> mask [[texture(1)]], uint2 pixel [[thread_position_in_grid]]) {
    if (pixel.x >= depth.get_width() || pixel.y >= depth.get_height()) return;
    float d = depth.read(pixel).r;
    float2 need = float2(1, 0);
    if (d > 0 && d <= style.timing.w) {
        float2 uv = (float2(pixel) + .5f) / float2(depth.get_width(), depth.get_height());
        float2 xy = (uv - k.zw) / k.xy * d;
        float3 point = (world * float4(xy.x, -xy.y, -d, 1)).xyz;
        uint slot;
        need.x = scanOpacity(point, style, cells, slot, 1);
        if (need.x < 1) {
            float wash = (pending[slot / 32] & (1u << (slot % 32))) ? 1 : 0;
            if (wash == 0 && tint.mask != 0) {
                CoverageUniforms recent = style;
                recent.grid.x = tint.mask;
                wash = scanOpacity(point, recent, fades, slot, 0);
            }
            // Weight before upsampling so the grey side of an edge adds no wash.
            need.y = tint.wash * wash * (1 - need.x);
        }
    }
    mask.write(float4(need, 0, 0), pixel);
}

vertex float4 scanMeshVertex(uint id [[vertex_id]]) {
    return float4(id == 1 ? 3 : -1, id == 2 ? 3 : -1, 0, 1);
}

struct ScanStyle { float4 screen, sensorX, sensorY, luma; };

fragment float4 scanMeshFragment(float4 position [[position]],
                                 texture2d<float> camera [[texture(0)]],
                                 texture2d<float> chroma [[texture(1)]],
                                 texture2d<float> mask [[texture(2)]],
                                 constant ScanStyle &style [[buffer(0)]]) {
    constexpr sampler pixel(coord::normalized, address::clamp_to_edge, filter::nearest);
    constexpr sampler sensor(coord::normalized, address::clamp_to_edge, filter::linear);
    float2 uv = position.xy / style.screen.xy;
    float3 view = float3(uv, 1);
    float2 xy = float2(dot(style.sensorX.xyz, view), dot(style.sensorY.xyz, view));
    float4 background;
    if (style.sensorX.w > 0) {
        float3 color = scanRGB(camera.sample(sensor, xy).r, chroma.sample(sensor, xy).rg,
                               style.sensorX.w == 2, style.sensorY.w == 1);
        if (style.screen.z > 0) {
            color = select(color / 12.92f, pow((color + .055f) / 1.055f, float3(2.4f)),
                           color > .04045f);
        }
        background = float4(color, 1);
    } else {
        background = camera.sample(pixel, uv);
    }
    float2 need = style.screen.w > 0 ? mask.sample(sensor, xy).rg : float2(1, 0);
    return scanVeil(background, need, style.luma);
}

struct MeshVertex {
    float4 position [[position]];
    float3 world;
};

vertex MeshVertex roomMeshVertex(uint id [[vertex_id]], device const float4 *vertices [[buffer(0)]],
                                 constant float4x4 &vp [[buffer(1)]]) {
    float4 v = vertices[id];
    return {vp * float4(v.xyz, 1), v.xyz};
}

#include "RoomSlab.h"
fragment float4 roomMeshFragment(MeshVertex in [[stage_in]], uint face [[primitive_id]],
                                  constant uint &count [[buffer(0)]],
                                  constant RoomSlab *cuts [[buffer(1)]],
                                  device const uchar *classes [[buffer(2)]]) {
    for (uint i=0; i<count; ++i) {
        if (classes[face] == uchar(cuts[i].centre.w) && insideCut(in.world, cuts[i]))
            discard_fragment();
    }
    float3 n = normalize(cross(dfdx(in.world), dfdy(in.world)));
    float light = .38 + .48 * abs(dot(n, normalize(float3(.35, 1, .55))));
    return float4(light * float3(.81, .92, .95), 1);
}
