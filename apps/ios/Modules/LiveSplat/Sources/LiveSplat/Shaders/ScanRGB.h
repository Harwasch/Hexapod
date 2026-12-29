#pragma once
inline float3 scanRGB(float y, float2 cbcr, bool videoRange, bool rec709) {
  float yy = videoRange ? (y * 255 - 16) / 219 : y;
  float2 c = (cbcr * 255 - 128) / (videoRange ? 224.0f : 255.0f);
  return clamp(float3(yy + (rec709 ? 1.5748f : 1.402f) * c.y,
    yy - (rec709 ? 0.187324f : 0.344136f) * c.x - (rec709 ? 0.468124f : 0.714136f) * c.y,
    yy + (rec709 ? 1.8556f : 1.772f) * c.x), 0.0f, 1.0f);
}

inline float4 scanVeil(float4 camera, float need, float4 luma) {
  if (need <= 0) return camera;
  float grey = dot(camera.rgb, luma.xyz) * luma.w;
  if (need >= 1) return float4(float3(grey), camera.a);
  return float4(mix(camera.rgb, float3(grey), need), camera.a);
}
