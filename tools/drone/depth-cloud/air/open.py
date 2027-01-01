import csv,json,os,sys
from pathlib import Path
import numpy as np
from collections import Counter
from cells import rays,a,b
sys.path.insert(0,os.environ['R'])
from compare_stats import read,cast
tag=sys.argv[1]
for start in map(int,sys.argv[2:]):
 s=Counter()
 for i in range(start,start+8):
  d=b/f'baseline/home-{i}'
  boxes=np.array(json.loads((d/'boxes.json').read_text()))
  log=[x.split() for x in (a/f'{tag}-{i}.events').read_text().splitlines() if x.startswith('H ')]
  cap,frames,stats,zs,ms=read(d,tag)
  for n,(t,f) in enumerate(frames.items()):
   items=[l for l in log if int(l[1])==n]
   if not items: continue
   j=np.array([int(l[2]) for l in items])
   w,h,l=f['width'],f['height'],f['lens']
   v=np.column_stack([((j%w+.5)/w-l['cx'])/l['fx'],(l['cy']-(j//w+.5)/h)/l['fy'],-np.ones(len(j))])
   y,_=cast(boxes,f['camera'],v)
   scale=np.linalg.norm(v,axis=1)
   x=np.array([ms[t,k][0] for k in j])*scale;y*=scale
   e=2*stats[t][0][0]*x+f['bound']
   same=np.array([int(l[3]) for l in items])
   s.update({'open_at_warning':len(j),'behind':int(sum(y>x+e)),'ahead':int(sum(y<x-e)),'near':int(sum(y<2)),'behindNear':int(sum((y>x+e)&(y<2))),'overlap':int(sum(same))})
 print('warning on prior free cell',start,s)
