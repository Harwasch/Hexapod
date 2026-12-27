struct RoomSlab { float4 plane, u, v, centre; };
inline bool insideCut(float3 point, constant RoomSlab &s) {
    float3 d = point - s.centre.xyz;
    return abs(dot(d, s.plane.xyz)) <= s.plane.w &&
           abs(dot(d, s.u.xyz)) <= s.u.w && abs(dot(d, s.v.xyz)) <= s.v.w;
}
