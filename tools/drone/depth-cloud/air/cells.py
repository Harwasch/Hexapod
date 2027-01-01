import numpy as np,sys,os,csv,json
from collections import Counter,defaultdict
from pathlib import Path
a=Path(os.environ['A']); b=a.parent
def rays(f,j):
 l=f['lens'];w=f['width'];h=f['height']
 u=((j%w+.5)/w-l['cx'])/l['fx'];v=(l['cy']-(j//w+.5)/h)/l['fy']
 cam=f['camera'];q=np.asarray(cam['rotation']);x=np.asarray([u,v,-1])
 return np.array(cam['position']),x+2*np.cross(q[:3],q[3]*x+np.cross(q[:3],x))
def track(home,tag,frames,boxes,passes):
 active=[set() for i in range(5)]
 obj=defaultdict(lambda:[set() for i in range(5)])
 ever=[set() for i in range(5)];spin=None
 summary=Counter()
 hist={}
 z={}
 if tag!='control':
  for l in (b/f'baseline/home-{home}/{tag}.txt').read_text().splitlines():
   if l.startswith('Z '):
    _,t,j,x=l.split();z[float(t),int(j)]=float(x)
 for l in (a/f'{tag}-{home}.events').read_text().splitlines():
  v=l.split();n=int(v[1])
  if v[0]=='H':continue
  if v[0]=='C':
   summary['confirm']+=1;summary['confirmReal']+=int(v[5]);summary['confirmWasOpen']+=int(v[6]);summary['confirmOpenReal']+=int(v[5])*int(v[6]);continue
  if v[0]=='S':
   if n==-1:spin=[k.copy() for k in active]
   else:
    for i,k in enumerate(active):summary[f'cell{i}']+=len(k)
    for k,h in zip(('body','bare','guard'),v[3:]): summary[k]+=int(h)
    assert len(active[3])==int(v[3])
    hist[n]={o:tuple(map(len,hits)) for o,hits in obj.items()}
   continue
  x,y,zz,o,mask,on=map(int,v[2:8]); k=(x,y,zz)
  for i in range(5):
   if mask&(1<<i):
    if on: active[i].add(k);obj[o][i].add(k);ever[i].add(k)
    else:active[i].discard(k);obj[o][i].discard(k)
  if on and n>=0 and mask&2:
   f=frames[n];t=f['time']
   for j in map(int,v[8].split(',')) if len(v)>8 else []:
    x0,d=rays(f,j); dist=f['metres'][j] if tag=='control' else z[t,j]
    e=(boxes[o]-x0)/np.where(d==0,1e-15,d)
    entry,exit=e.min(axis=0).max(),e.max(axis=0).min()
    through=entry<=exit and 0<=entry<=dist
    passes.append((home,tag,t,j,o,*k,bool(mask&1),dist*np.linalg.norm(d),'through' if through else 'beside',*(x0+d*dist)))
 for i in range(5):
  for key,s in [('spin',spin[i]),('ever',ever[i]),('new',ever[i]-spin[i]),('end',active[i])]:summary[key+str(i)]=len(s)
 return hist,summary
def report(start,end,fn,tags,output):
 by=defaultdict(set)
 for row in csv.DictReader(open(fn)):
  if float(row['registered'])>=2:continue
  for i,(x,rel) in enumerate([('old','originalRel'),('new','rel')]):
   if float(row[x])>0 and abs(float(row[x])-float(row['registered']))<=2*float(row[rel])*float(row[x])+float(row['bound']):
    by[int(row['site'].split('-')[1]),i].add((float(row['t']),int(float(row['box']))))
 out=[];totals=defaultdict(Counter);passes=[]
 for h in range(start,end+1):
  path=b/f'baseline/home-{h}'
  frames=[json.loads(l[6:]) for l in (path/'worker.log').read_text().splitlines() if l.startswith('depth ')]
  boxes=np.asarray(json.loads((path/'boxes.json').read_text()))
  histories={}
  for tag in tags:
   histories[tag],s=track(h,tag,frames,boxes,passes);totals[tag]+=s
  for n,f in enumerate(frames):
   for t,o in sorted(by[h,0]-by[h,1]):
    if t!=f['time']:continue
    out.append([h,t,o,*[v for tag in tags for v in histories[tag][n].get(o,[0]*5)]])
 with open(a/(output+'-lost.csv'),'w') as stream:
  wr=csv.writer(stream);wr.writerow(['home','time','box']+[tag+'_'+name for tag in tags for name in ['centre','overlap','radius','body','cube_radius']]);wr.writerows(out)
 with open(a/(output+'-rays.csv'),'w') as stream:
  wr=csv.writer(stream);wr.writerow('home tag time j box x y z centre range type ex ey ez'.split());wr.writerows(passes)
 print(output,len(out),'lost',np.sum([row[3:] for row in out],axis=0))
 for tag in tags:
  p=[v for v in passes if v[1]==tag]
  print(tag,dict(totals[tag]),'new overlap contributors',Counter(v[10] for v in p))
if __name__=='__main__':
 report(int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4].split(),sys.argv[5])
