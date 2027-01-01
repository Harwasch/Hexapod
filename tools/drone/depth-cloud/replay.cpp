#include <cstdio>
#include <cassert>
#include <map>
#include <ctime>
#include <optional>
#include "Stereo.hpp"
using namespace vision;
FILE *file;
template<class T> T read(T x = {}) {
  if (fread(&x, sizeof(x), 1, file)!=1) abort();
  return x;
}
Image pixels() {
  Camera k = read(Camera({1,1,1,1,0,0}));
  assert(k.w==480 && k.h==270);
  std::vector<uint8_t> buf(k.w*k.h);
  if(fread(buf.data(),buf.size(),1,file)!=1) abort();
  Image im({k.w,k.h,1,1,0,0},buf.data());
  im.k=k;
  return im;
}
int main(int argc, char **argv) {
  file=fopen(argv[1],"rb");
  if(!file) return 2;
  std::map<double,Image> images;
  auto view=[&]() {
    double t=read<double>();
    Pose p=read<Pose>();
    if(!images.count(t)) images.emplace(t,pixels());
    return Observation{images.at(t),p,{},t};
  };
  int n;
  while(fread(&n,sizeof(n),1,file)==1) {
    assert(n>=2 && n<=24);
    Window window;
    window.nextPhase=read<int>();
    window.lastDepth=read<double>();
    window.lastTracks=read<double>();
    window.attempts=read<int>();
    int w=read<int>(),h=read<int>();
    double spin=read<double>(),speed=read<double>(),yaw=read<double>();
    int field=read<int>();
    auto now=view();
    for(int i=0;i<n;++i) window.history.push_back(view());
    std::optional<Image> raw;
    if(field)raw=pixels();
    for(int i=0;i<(argc==3 ? atoi(argv[2]):1);++i){
      Window a=window; auto b=now;
      std::vector<float> out(w*h,0);
      clock_t start=clock();
      auto rel=a.measure(b,out.data(),w,h,spin,speed,yaw,raw?&*raw:nullptr);
      auto elapsed=clock()-start;
      printf("F %.17g %.17g %.6g %d %zu\n",now.time,rel,elapsed*1000./CLOCKS_PER_SEC,field,b.points.size());
      if(i==0 && rel>0)for(int j=0;j<w*h;++j) if(out[j])printf("Z %.17g %d %.9g\n",now.time,j,out[j]);
    }
  }
}
