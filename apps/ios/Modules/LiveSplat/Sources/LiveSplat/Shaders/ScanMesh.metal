#include <metal_stdlib>
using namespace metal;
#include "ScanRGB.h"

struct ScanVertex {
    packed_float3 world;
    float fade;
    char4 hint;
};

struct MeshVertex {
    float4 position [[position]];
    float3 world;
    float fade;
    float2 direction;
    float closer;
};

vertex MeshVertex roomMeshVertex(uint id [[vertex_id]], device const float4 *vertices [[buffer(0)]],
                                 constant float4x4 &vp [[buffer(1)]]) {
    float4 v = vertices[id];
    return {vp * float4(v.xyz, 1), v.xyz, 0, float2(0), 0};
}

// MeshCellTable uses the same wrapping products, floor for negative
// coordinates and linear probing. Load is <= 1/2, with zero reserved for empty.
inline float2 modelFade(float3 world, uint2 grid, device const int4 *cells) {
    int3 key = int3(floor(world * as_type<float>(grid.y)));
    uint3 bits = as_type<uint3>(key);
    uint slot = (bits.x * 73856093u ^ bits.y * 19349663u ^ bits.z * 83492791u) & grid.x;
    for (uint n = 0; n <= grid.x; ++n) {
        int4 entry = cells[slot];
        if (entry.w == 0) break;
        if (all(entry.xyz == key)) {
            // count saturated at 3, separated, head-on.
            return float2((entry.w & 15) == 15 ? 0.0f : 0.5f, (entry.w & 16) ? 1.0f : 0.0f);
        }
        slot = (slot + 1) & grid.x;
    }
    return float2(1.0f, 0.0f);
}

vertex MeshVertex scanMeshVertex(uint id [[vertex_id]], device const ScanVertex *vertices [[buffer(0)]],
                                 constant float4x4 &vp [[buffer(1)]],
                                 constant float2 &targetSize [[buffer(2)]],
                                 constant float4x4 &model [[buffer(3)]],
                                 constant uint2 &grid [[buffer(4)]],
                                 device const int4 *cells [[buffer(5)]],
                                 constant float4x4 &coverageModel [[buffer(6)]]) {
    ScanVertex v = vertices[id];
    float3 world = (model * float4(float3(v.world), 1)).xyz;
    if (grid.x != 0 && v.fade >= 0) {
        float3 lookup = (coverageModel * float4(float3(v.world), 1)).xyz;
        float2 state = modelFade(lookup, grid, cells);
        v.fade = state.x;
        v.hint.w = char(state.y); // Direction hints are used only outside still mode.
    }
    float4 clip = vp * float4(world, 1);
    float4 delta = vp * float4(float3(v.hint.xyz), 0);
    // Derivative of clip.xy / clip.w, up to a positive scale. Account for
    // drawable aspect and Metal's downward screen Y before interpolation.
    float2 pixels = (delta.xy * clip.w - clip.xy * delta.w) * float2(targetSize.x, -targetSize.y);
    float2 direction = dot(pixels, pixels) > 0 ? normalize(pixels) : float2(0);
    return {clip, world, v.fade, direction, float(v.hint.w)};
}

struct ScanStyle {
    float4 stripe;  // width, period, opacity, camera multiplier
    float4 edge;    // white width and opacity, red contour width and threshold
    float4 ink;     // red RGB, dot radius
    float4 screen;  // drawable width, height, crawl offset, still mode
    float4 sensorX, sensorY, outputFlags;
};

fragment float4 scanMeshFragment(MeshVertex in [[stage_in]],
                                 float3 bary [[barycentric_coord]],
                                 texture2d<float> camera [[texture(0)]],
                                 texture2d<float> chroma [[texture(1)]],
                                 constant ScanStyle &style [[buffer(0)]]) {
    // Derivatives must run before any lanes return the unmodified camera.
    float gradient = fwidth(in.fade);
    float2 targetSize = style.screen.xy;
    constexpr sampler pixel(coord::normalized, address::clamp_to_edge, filter::nearest);
    float2 uv = in.position.xy / targetSize;
    float4 background;
    if (style.sensorX.w > 0) {
        constexpr sampler sensor(coord::normalized, address::clamp_to_edge, filter::linear);
        float3 view = float3(uv, 1);
        float2 xy = float2(dot(style.sensorX.xyz, view), dot(style.sensorY.xyz, view));
        float3 color = scanRGB(camera.sample(sensor, xy).r, chroma.sample(sensor, xy).rg,
                               style.sensorX.w == 2, style.sensorY.w == 1);
        if (style.outputFlags.x > 0) {
            color = select(color / 12.92f, pow((color + .055f) / 1.055f, float3(2.4f)),
                           color > .04045f);
        }
        background = float4(color, 1);
    } else {
        background = camera.sample(pixel, uv);
    }
    if (style.screen.w > 0) {
        float3 pixels = bary / max(fwidth(bary), float3(1e-6));
        if (in.fade < 0) return background;
        float edge = 1 - smoothstep(.4, 1.4, min(pixels.x, min(pixels.y, pixels.z)));
        float3 color = in.fade < .25 ? float3(.1, 1, .5)
                      : in.fade < .75 ? float3(1, .56, .05) : style.ink.rgb;
        float2 cell = fract(in.position.xy / 9.0f) - .5f;
        float stipple = 1 - smoothstep(.09f, .20f, length(cell));
        float alpha = in.fade < .25 ? edge * .52
                    : in.fade < .75 ? max(edge * .68f, .08f + stipple * .72f) : .035f + edge * .74f;
        float pulse = style.outputFlags.y * saturate(in.closer);
        color = mix(color, float3(.58f, 1.0f, .92f), pulse);
        return float4(mix(background.rgb, color, max(alpha, pulse * .32f)), background.a);
    }
    if (in.fade <= 0) return background;

    float need = saturate(in.fade);
    float period = style.stripe.y;
    float2 p = in.position.xy;
    float distance;
    float notchMask = 1;
    if (in.closer >= .5) {
        float2 cell = (fract(p / period) - .5) * period;
        distance = length(cell) - style.ink.w;
    } else {
        bool guided = dot(in.direction, in.direction) > 1e-4;
        float2 dir = guided ? normalize(in.direction) : float2(.70710678, -.70710678);
        // Pivot about the display centre to limit phase shifts as the phone turns.
        if (guided) p -= .5 * targetSize;
        float across = abs(fract(dot(p, float2(-dir.y, dir.x)) / period) - .5) * period;
        distance = across - .5 * style.stripe.x;
        if (guided) {
            // Translation along a continuous stripe is invisible. Carry a
            // pointed white notch along its length, tip first, every period.
            float along = dot(p, dir) + across - style.screen.z;
            float notch = abs(fract(along / period + .5) - .5) * period;
            notchMask = smoothstep(-.5, .5, notch - style.edge.x);
        }
    }

    float core = (1 - smoothstep(-.5, .5, distance)) * notchMask;
    float rim = 1 - smoothstep(-.5, .5, distance - style.edge.x);
    float3 red = style.ink.xyz;
    float3 dim = background.rgb * style.stripe.w;
    float3 outlined = mix(dim, float3(1), rim * style.edge.y);
    float3 painted = mix(outlined, red, core * style.stripe.z);

    // Centre the contour halfway between covered and the last quarter of
    // need. Uniform triangles have no contour. Fade even subpixel slivers.
    float threshold = style.edge.w;
    float contour = 0;
    if (gradient > 0) {
        float pixels = abs(need - threshold) / gradient;
        contour = saturate(.5 * style.edge.z + .5 - pixels) * smoothstep(0.0, .5 * threshold, need);
    }
    float3 color = mix(background.rgb, painted, need);
    return float4(mix(color, red, contour), background.a);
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
