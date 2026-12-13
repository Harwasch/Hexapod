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
                                 texture2d<float, access::read> camera [[texture(0)]],
                                 constant float4 &style [[buffer(0)]]) {
    float3 normal = normalize(cross(dfdx(in.world), dfdy(in.world)));
    float light = abs(dot(normal, normalize(float3(.35, 1, .55))));
    float3 grey = float3(.32 + .4 * light);
    float3 background = camera.read(uint2(in.position.xy)).rgb;
    float3 base = mix(background, grey, .13);
    // Perpendicular distance in drawable pixels, independent of world depth.
    float halfWidth = style.x * .5;
    float period = style.y;
    float phase = (in.position.x + in.position.y) * 0.70710678 / period;
    float band = 1 - smoothstep(halfWidth - .6, halfWidth + .6,
                                abs(fract(phase) - .5) * period);
    float3 red = float3(232, 37, 26) / 255.0;
    return float4(mix(base, red, band * style.z * saturate(in.fade)), 1);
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
