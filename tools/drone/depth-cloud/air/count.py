from open import *
for start in map(int,sys.argv[2:]):
 data={}
 cols=['original','numeric','tentative']
 for i in range(start,start+8):
  d=b/f'baseline/home-{i}'
  boxes=np.array(json.loads((d/'boxes.json').read_text()))
  cap,frames,stats,zs,ms=read(d,tag)
  for t,f in frames.items():
   j=np.array([k for k,x in enumerate(f['metres']) if x or (t,k) in zs or (t,k) in ms])
   if not len(j):continue
   w,h,l=f['width'],f['height'],f['lens']
   v=np.column_stack([((j%w+.5)/w-l['cx'])/l['fx'],(l['cy']-(j//w+.5)/h)/l['fy'],-np.ones(len(j))])
   y,ids=cast(boxes,f['camera'],v)
   scale=np.linalg.norm(v,axis=1);y*=scale
   old=np.array([f['metres'][k] for k in j])*scale
   new=np.array([zs.get((t,k),0.) for k in j])*scale
   hints=np.array([ms.get((t,k),[0])[0] for k in j])*scale
   for mode,x in enumerate((old,new,hints)):
    e=2*(f['relative'] if mode==0 else stats[t][0][0])*x+f['bound']
    for idx in np.where((x>0)&(y<2)&(abs(x-y)<=e))[0]:
     data.setdefault((i,t,ids[idx]),np.zeros(3,int))[mode]+=1
 with open(a/f'{tag}-near{start}.csv','w') as out:
  wr=csv.writer(out);wr.writerow(['home','time','box']+cols)
  for key,counts in sorted(data.items()):wr.writerow([*key,*counts])
 q=[set((i,o) for (i,t,o),r in data.items() if r[k]) for k in range(3)]
 print(start,'unique near objects',list(map(len,q)),'numeric lost',q[0]-q[1],'no evidence',q[0]-q[1]-q[2])
 for i,o in sorted(q[0]-q[1]|{(6,29),(10,29),(10,30)}):
  r=np.array([r for (h,t,j),r in data.items() if (h,j)==(i,o)])
  if len(r): print(i,o,'rays',r.sum(axis=0),'pictures',(r>0).sum(axis=0))
 if start==1:
  for site in ['ranch-9','factory-4']:
   rows=list(csv.DictReader(open(a/(tag+site+'.csv'))))
   for cond in ('all','in map'):
    n=Counter()
    for r in rows:
     default,x,y,e=map(float,[r['old'],r['new'],r['registered'],r['bound']])
     if cond!='all' and y>12:continue
     was=default and abs(default-y)<=2*float(r['originalRel'])*default+e
     now=x and abs(x-y)<=2*float(r['rel'])*x+e
     n.update({'old':int(default>0),'correct':int(was),'new':int(x>0),'right':int(now),'same':int(was and now),'new good':int(not was and now)})
    print(site,cond,n)
