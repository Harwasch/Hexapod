#include <metal_stdlib>
using namespace metal;

struct MeshVertex {
    float4 position [[position]];
    float3 world;
    float fade;
};

vertex MeshVertex scanMeshVertex(uint id [[vertex_id]], device const float4 *vertices [[buffer(0)]],
                                 constant float4x4 &vp [[buffer(1)]]) {
    float4 v = vertices[id];
    return {vp * float4(v.xyz, 1), v.xyz, v.w};
}

fragment float4 scanMeshFragment(MeshVertex in [[stage_in]],
                                 texture2d<float> camera [[texture(0)]],
                                 constant float4 &style [[buffer(0)]],
                                 constant float2 &targetSize [[buffer(1)]]) {
    // Metal handles BGRA ordering and each texture's sRGB transfer. Preserve HDR and
    // alpha. A covered front face must still write depth to occlude rear stripes.
    constexpr sampler pixel(coord::normalized, address::clamp_to_edge, filter::nearest);
    float4 background = camera.sample(pixel, in.position.xy / targetSize);
    if (in.fade <= 0) return background;
    // Perpendicular distance in drawable pixels, independent of world depth.
    float halfWidth = style.x * .5;
    float period = style.y;
    float phase = (in.position.x + in.position.y) * 0.70710678 / period;
    float band = 1 - smoothstep(halfWidth - .6, halfWidth + .6,
                                abs(fract(phase) - .5) * period);
    float3 red = float3(232, 37, 26) / 255.0;
    float alpha = band * style.z * saturate(in.fade);
    return float4(mix(background.rgb, red, alpha), background.a);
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
