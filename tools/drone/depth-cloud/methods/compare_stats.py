import sys, csv,json
from pathlib import Path
import numpy as np
b=Path(__file__).parents[1]
sys.path.insert(0,str(b))
from diagnose import read
from range_audit import cast
cases=[(7,41.622,1978),(8,43.525,1576),(8,45.809,1775),(8,45.809,1832)]
def collect(d,method):
 cap,frames,stats,zs,_=read(d,method)
 boxes=np.asarray(json.loads((d/'boxes.json').read_text()))
 for t,f in frames.items():
  z=np.array([zs.get((t,j),0) for j in range(len(f['metres']))],np.float32)
  z0=np.array(f['metres'],np.float32)
  j=np.where((z0>0)|(z>0))[0]
  w,h,l=f['width'],f['height'],f['lens']
  rays=np.column_stack([((j%w+.5)/w-l['cx'])/l['fx'],(l['cy']-(j//w+.5)/h)/l['fy'],-np.ones(len(j))])
  scale=np.linalg.norm(rays,axis=1)
  y,ids=cast(boxes,f['camera'],rays)
  ac,seen=cast(boxes,dict(position=cap[t][:3],rotation=cap[t][3:7]),rays)
  rel=stats[t][0][0]
  for key in cases:
   if d.parent.name=='older' and d.name=='home-'+str(key[0]) and round(t,3)==key[1]:
    k=key[2];r=int(np.where(j==k)[0][0]);x=z[k]*scale[r];true=y[r]*scale[r]
    print('case',key,round(x,3),round(true,3), 'drop' if not x else 'ok' if abs(x-true)<=2*rel*x+f['bound'] else 'bad')
  yield [len(j),d.name,t,j,z0[j]*scale,z[j]*scale,y*scale,ac*scale,ids,seen,f['relative'],rel,f['bound'],np.median([r[1] for r in stats[t]])]
def summary(dirs,method,save='',full=False):
 rows=[q for d in dirs for q in collect(d,method)]
 if not rows:return
 print('----',method,len(rows), 'frames, time',np.round([np.mean([q[-1] for q in rows]),np.percentile([q[-1] for q in rows],95)],3))
 frame,px,old,z,y,c,boxes,seen,orig,rel,bound=np.array([[i,j,*[q[k][h] for k in range(4,10)],*q[10:13]] for i,q in enumerate(rows) for h,j in enumerate(q[3])]).T
 if save:
  with open(save,'w') as out:
   w=csv.writer(out);w.writerow('site t j old new registered capture box seen originalRel rel bound'.split())
   for i,j,*rest in zip(frame,px,old,z,y,c,boxes,seen,orig,rel,bound):w.writerow([*rows[int(i)][1:3],int(j),*rest])
 sets=[]
 for x,r in [(old,orig),(z,rel)]:
  k=x>0;e=2*r*x+bound;bad=(abs(x-y)>e)&k;err=abs(x/y-1)
  print('base' if x is old else 'new','pub',len(set(frame[k])),'n',k.sum(),'usable',(k&(r<=.1)).sum(),'miss',bad.sum(),round(bad.sum()*1000/max(k.sum(),1),2),'/k','P50..max',np.round(np.percentile(err[k]*100,[50,90,99,99.9,100]),2) if k.any() else '-', 'gt10',sum(k&(err>.10)), 'over',sum((x-y>e)&k))
  hits=[]
  for label,truth,obj in [('reg',y,boxes),('act',c,seen)]:
   near=k&(truth<2)
   ok=near&(abs(x-truth)<=e)
   a=set(zip(frame[ok],obj[ok]))
   hits.append(a)
   print(label,'near',near.sum(),'hits',len(a),'bad',sum(near&~ok),'all wrong',sum(k&(abs(x-truth)>e)),end=' ')
  sets.append(hits)
  print()
  if full:
   for n in range(4):
    p=k&(np.digitize(y,[1,2,4])==n)
    if p.any():print(n,p.sum(),round(p.sum()/len(rows),2),np.round(np.percentile(err[p]*100,[50,90,99,99.9,100]),2),bad[p].sum(),round(np.mean(bad[p])*100,3))
 print('lost/gained',[(len(a-b),len(b-a)) for a,b in zip(*sets)],'readings same pixel',sum((z>0)&(old>0)))
 return frame,px,old,z,y,c,boxes,seen,orig,rel,bound
if __name__=='__main__':
 summary(list(map(Path,sys.argv[2:])),sys.argv[1])
