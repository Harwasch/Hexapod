// Invented metric scene. Local axes are across, up, and forward into the room.
// No geometry is linked into the replay process.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>
#include "COptics.h"

namespace {
struct V { float x,y,z; };
float grain(float x,float y,int key,float pitch) {
  uint32_t h=uint32_t(std::floor(x/pitch)+4096)*2246822519u
             ^ uint32_t(std::floor(y/pitch)+4096)*3266489917u ^ uint32_t(key)*2654435761u;
  h ^= h>>16; h *= 0x7feb352du; h ^= h>>15;
  return float(h>>24)/127.5f-1.f;
}
float texture(float x,float y,int key,bool pattern,float light) {
  float coarse=grain(x,y,key,.34f);
  float fine=grain(x,y,key,.043f)+.55f*grain(x,y,key,.018f)+.6f*grain(x,y,key,.112f);
  return light+coarse*(pattern?21:7)+fine*(pattern?52:2);
}
float intersect(V p,V d,const float *box) {
  float lo=0,hi=100;
  auto clip=[&](float a,float b,float q,float v){
    float x=(a-q)/v,y=(b-q)/v;
    lo=std::max(lo,std::min(x,y));hi=std::min(hi,std::max(x,y));
  };
  clip(box[0],box[3],p.x,d.x);clip(box[1],box[4],p.y,d.y);clip(box[2],box[5],p.z,d.z);
  return lo<hi?lo:100;
}
}
extern "C" void draw(int w,int h,int key,int pattern,int dark,float gap,
                     const float *camera,const float *boxes,int count,
                     int cable,float thickness,uint8_t *image,float *depth) {
  V p{camera[0],camera[1],camera[2]};
  float half=gap*.5f;
  for(int y=0;y<h;y++) for(int x=0;x<w;x++){
    const float u=(x+.5f-w*.5f)/(.55f*w),v=(h*.5f-y-.5f)/(.55f*w);
    V d{camera[3]*u+camera[4],v,camera[3]-camera[4]*u};
    // Outer room, two faces of the partition, reveals and parked door.
    float z=(2.1f-p.z)/d.z;
    int surface=0;
    auto nearer=[&](float r,int s){if(r>0 && r<z){z=r;surface=s;}};
    nearer(((v>0?2.56f:0)-p.y)/v,1);
    nearer(((d.x>0?2.5f:-2.5f)-p.x)/d.x,2);
    for(float plane:{-.06f,.06f}){
      float t=(plane-p.z)/d.z;
      if(std::abs(p.x+d.x*t)>=half || p.y+d.y*t>=2) nearer(t,3);
    }
    for(int sign:{-1,1}){
      float t=(sign*half-p.x)/d.x;
      if(std::abs(p.z+t*d.z)<=.06f) nearer(t,4);
    }
    float top=(2-p.y)/d.y;
    if(std::abs(p.z+top*d.z)<=.06f) nearer(top,4);
    float leaf[]={half+.012f,0,.06f,half+.048f,2,.06f+gap};
    nearer(intersect(p,d,leaf),5);
    for(int b=0;b<count;b++) nearer(intersect(p,d,boxes+7*b),6+b);
    float a=p.x+z*d.x,b=p.y+z*d.y,c=p.z+z*d.z;
    bool trim=surface==4 || (surface==3 && std::abs(a)<half+.105f && b<2.105f);
    float light=surface==1?98:(surface==0?135:115);
    if(trim) light=dark?31:203;
    if(surface==5)light=82;
    if(surface==1)b=c;
    if(surface==2||surface==4||surface==5)a=c;
    if(surface==0 && (std::abs(a)>.38f && std::abs(a)<.86f) && b>.38f && b<1.67f)
      light=72;
    float tone=texture(a,b,key+surface,pattern,light);
    if(surface>=6)tone=boxes[(surface-6)*7+6];
    if(cable){
      float t=-p.z/d.z, xx=p.x+d.x*t, yy=p.y+d.y*t-1;
      float miss=std::abs(cable==1?yy:cable==2?xx:(xx-yy)*.70710678f);
      float footprint=t/(.55f*w);
      if(t<z && std::abs(xx)<half && std::abs(yy)<1){
        float alpha=std::clamp((.5f*(thickness+footprint)-miss)/footprint,0.f,
                               std::min(1.f,thickness/footprint));
        tone+=alpha*(18-tone);
        if(miss<thickness*.5f)z=t;
      }
    }
    image[y*w+x]=uint8_t(std::clamp(tone+.5f,0.f,255.f));
    depth[y*w+x]=z;
  }
}

// Stock e2e sensor, scalar settings and temporal state from VirtualCamera.
// Achromatic scene so the luma blend is also the per-channel RGB blend.
extern "C" void expose(int seed,int n,const float *motion,const float *depth,
                       const uint8_t *raw,uint8_t *output) {
  constexpr int size=480*270;
  std::vector<uint8_t> rgb(3*size),out(3*size),prev(size);
  double gain=1;
  for(int i=0;i<n;i++){
    for(int j=0;j<size;j++)rgb[j*3]=rgb[j*3+1]=rgb[j*3+2]=raw[i*size+j];
    auto gray=output+size*i;
    Optics optics{480,270,264,264,240,135,1.f/120,.012f,.1f,1,float(gain),
                  uint32_t(seed)+uint32_t(i)*2654435761u,1,180,4};
    auto s=exposeRGB(optics,motion+12*i,depth+size*i,rgb.data(),out.data(),gray);
    int weight=int(std::round(256*.82*std::max(0.,1-s.frameMotion/.25)));
    for(int j=0;j<size;j++){
      if(i && weight && std::abs(gray[j]-prev[j])<=40)
        gray[j]=uint8_t(((256-weight)*gray[j]+weight*prev[j]+128)/256);
      prev[j]=gray[j];
    }
    indoorPicture(480,270,18,18,.18f,3,out.data(),gray);
    double target=std::clamp(gain*std::pow(112/std::max(1.,double(s.mean)),2),.5,4.);
    gain+=(target-gain)*(1-std::exp(-.1/.4));
  }
}
