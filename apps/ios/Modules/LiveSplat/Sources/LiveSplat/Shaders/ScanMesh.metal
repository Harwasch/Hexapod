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
    float phase = (in.position.x + in.position.y) * 0.70710678 / (2 * style.x);
    float band = 1 - smoothstep(style.x * .5 - .6, style.x * .5 + .6,
                                abs(fract(phase) - .5) * 2 * style.x);
    float3 red = float3(232, 37, 26) / 255.0;
    return float4(mix(base, red, band * style.y * saturate(in.fade)), 1);
}
