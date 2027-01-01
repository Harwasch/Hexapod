import sys,os
from collections import Counter
sys.path.insert(0,os.environ['R'])
from compare_stats import *
a=Path(os.environ['A'])
def report(dirs,tag,name):
 out=a/(tag+name+'.csv')
 print(name)
 summary(dirs,tag,out,True)
 old=set();new=set();extra=set();hints=Counter()
 for q in csv.DictReader(open(out)):
  t=float(q['t']);truth=float(q['registered'])
  if truth>=2:continue
  for into,col,rel in [(old,'old','originalRel'),(new,'new','rel')]:
   x=float(q[col])
   if x and abs(x-truth)<=2*float(q[rel])*x+float(q['bound']):into.add((q['site'],round(t,3),int(float(q['box']))))
 for d in dirs:
  _,frames,stats,zs,ms=read(d,tag)
  boxes=np.asarray(json.loads((d/'boxes.json').read_text()))
  for t,f in frames.items():
   j=np.array([idx for time,idx in ms if time==t])
   if not len(j):continue
   w,h,l=f['width'],f['height'],f['lens']
   rays=np.column_stack([((j%w+.5)/w-l['cx'])/l['fx'],(l['cy']-(j//w+.5)/h)/l['fy'],-np.ones(len(j))])
   y,ids=cast(boxes,f['camera'],rays)
   scale=np.linalg.norm(rays,axis=1)
   x=np.array([ms[t,k][0] for k in j])*scale;y*=scale
   assert not any((t,k) in zs for k in j)
   e=2*stats[t][0][0]*x+f['bound']
   hints.update({'n':len(j),'behind':int(sum(y>x+e)),'ahead':int(sum(y<x-e)),'near':int(sum(y<2)),'behindNear':int(sum((y>x+e)&(y<2))),'insideCell':int(sum(abs(y-x)<.08))})
   for i in np.where((y<2)&(abs(y-x)<=e))[0]:extra.add((d.name,round(t,3),int(ids[i])))
 print('tentative',hints,'combined',len(new|extra),'old',len(old),'numeric lost',len(old-new),'combined lost',len(old-new-extra),'objects lost',set((d,i) for d,t,i in old)-set((d,i) for d,t,i in new|extra))
 print('lost',sorted(old-new-extra)[:25])
 print('rescued by hints',sorted((old-new)&extra)[:25])
if __name__=='__main__':
 tag=sys.argv[1]
 for start in map(int,sys.argv[2:] or ['1']):
  report([b/'baseline'/f'home-{i}' for i in range(start,start+8)],tag,str(start))
  if start==1:
   for d in ('ranch-9','factory-4'):report([b/'baseline'/d],tag,d)
   summary([b/'older'/f'home-{i}' for i in [7,8]],tag)
