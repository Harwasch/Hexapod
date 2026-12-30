#pragma once
inline float3 scanRGB(float y, float2 cbcr, bool videoRange, bool rec709) {
  float yy = videoRange ? (y * 255 - 16) / 219 : y;
  float2 c = (cbcr * 255 - 128) / (videoRange ? 224.0f : 255.0f);
  return clamp(float3(yy + (rec709 ? 1.5748f : 1.402f) * c.y,
    yy - (rec709 ? 0.187324f : 0.344136f) * c.x - (rec709 ? 0.468124f : 0.714136f) * c.y,
    yy + (rec709 ? 1.8556f : 1.772f) * c.x), 0.0f, 1.0f);
}

inline float3 scanLinear(float3 c) {
  return select(c / 12.92f, pow((c + 0.055f) / 1.055f, float3(2.4f)), c > 0.04045f);
}
inline float3 scanEncoded(float3 c) {
  return select(c * 12.92f, 1.055f * pow(max(c, float3(0.0031308f)), float3(1 / 2.4f)) - 0.055f, c > 0.0031308f);
}

inline float4 scanVeil(float4 camera, float2 need, float4 luma, bool linear) {
  if (need.x <= 0 && need.y <= 0) return camera;
  float grey = dot(camera.rgb, luma.xyz) * luma.w;
  if (need.x >= 1) return float4(float3(grey), camera.a);
  float3 base = mix(camera.rgb, float3(grey), need.x);
  if (need.y <= 0) return float4(base, camera.a);
  // The wash is a display colour. Add it there so linear targets look the same.
  float3 shown = linear ? scanEncoded(camera.rgb) : camera.rgb;
  float white = max(0.f, min(shown.r, min(shown.g, shown.b)));
  float3 cool = float3(-white, 0, min(white, max(0.f, 1 - shown.b))) * need.y;
  return float4(linear ? scanLinear(scanEncoded(base) + cool) : base + cool, camera.a);
}
