#pragma once
inline float3 scanRGB(float y, float2 cbcr, bool videoRange, bool rec709) {
  float yy = videoRange ? (y * 255 - 16) / 219 : y;
  float2 c = (cbcr * 255 - 128) / (videoRange ? 224.0f : 255.0f);
  return clamp(float3(yy + (rec709 ? 1.5748f : 1.402f) * c.y,
    yy - (rec709 ? 0.187324f : 0.344136f) * c.x - (rec709 ? 0.468124f : 0.714136f) * c.y,
    yy + (rec709 ? 1.8556f : 1.772f) * c.x), 0.0f, 1.0f);
}
