from compare_stats import *
from collections import Counter
out,folder,method = Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]
for name,sites in [('dev',range(1,5)),('seen',range(5,9)),('all8',range(1,9)),('new8',range(9,17)),('ranch',()),('factory',())]:
 ds=[folder/f'home-{i}' for i in sites] if sites else sorted(folder.glob(name+'-*'))
 if not ds or not all((d/(method+'.txt')).exists() for d in ds): continue
 times=[]
 for d in ds:
  _,frames,st,orig,_=read(d,'control')
  assert set(frames).issubset(st)
  for t,f in frames.items():
   assert abs(st[t][0][0]-f['relative'])<1e-10
   assert all(orig.get((t,j),0)==np.float32(z) for j,z in enumerate(f['metres']))
   times.append(np.median([r[1] for r in st[t]]))
 if not times:continue
 print(name,'baseline time',np.round([np.mean(times),np.percentile(times,95)],3))
 summary(ds,method,out/(name+'.csv'),True)
