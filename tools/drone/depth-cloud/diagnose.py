import sys, json, csv, math
import numpy as np
from collections import Counter
from pathlib import Path
sys.path.insert(0,'apps/ios/Modules/DroneTrack/Benchmarks')
from range_audit import audit

def read(d,method):
 cap={};frames={};stats={};zs={};matches={}
 for l in (d/'worker.log').read_text().splitlines():
  if l.startswith('capture '):
   x=json.loads(l[8:]);cap[x[0]]=np.array(x[1:])
  if l.startswith('depth '):
   x=json.loads(l[6:]);frames[x['time']]=x
 for l in (d/(method+'.txt')).read_text().splitlines():
  q,t,*a=l.split();t=float(t)
  if q=='F':stats.setdefault(t,[]).append(list(map(float,a)))
  elif q=='Z':zs[t,int(a[0])]=np.float32(a[1])
  elif q=='M':matches[t,int(a[0])]=np.array(a[1:],float)
 return cap,frames,stats,zs,matches

def rotate(q,r,inverse=False):
 v=q[3:6]*(-1 if inverse else 1)
 return r+2*np.cross(v,q[6]*r+np.cross(v,r))
def geometry(a,b,p,q):
 direction=rotate(b,rotate(a,p),True);offset=rotate(b,a[:3]-b[:3],True)
 d=np.cross(direction,q);t=np.cross(offset,q)
 rho=-np.dot(d,t)/np.dot(t,t)
 return rho

def diagnose(d):
 cap,frames,stats,zs,matches=read(d,'match')
 rows=list(audit(d))
 for t,f in frames.items():
  assert abs(stats[t][0][0]-f['relative'])<1e-10
  assert all(zs.get((t,j),0)==np.float32(z) for j,z in enumerate(f['metres']))
 for t,j,x,e,y,c,obj,seen,cause in rows:
  if cause=='covered':continue
  f=frames[t]; a=cap[t];m=matches[t,j]
  u,v,pa,pb,sigma,first,second=m[:7]
  p=np.array([((j%64+.5)*7.5-240)/264, (135-(j//64+.5)*7.5)/264,-1])
  actual=[];match=[];smear=[a[7]]
  for k in [7,20]:
   rt=m[k];b=cap[rt];xx,yy,rev,alt,runner=m[k+8:k+13]
   q=np.array([(xx-239.5)/264,(134.5-yy)/264,-1])
   actual.append(geometry(a,b,p,q))
   smear.append(b[7])
   match.append((rev,alt-runner))
  corrected=np.linalg.norm(p)*(pa**2+pb**2)/(pa**2*actual[0]+pb**2*actual[1])
  yield dict(home=d.name,t=round(t,3),pixel=j,cause=cause,box=obj,seen=seen,x=x,e=e,y=y,c=c,corrected=corrected,pose=abs(corrected-c)<=e,
    own=abs(x-y)<=2*x*sigma+f['bound'],pa=pa,pb=pb,smear=max(smear),reverse=max(k[0] for k in match),margin=min(k[1] for k in match),far=match[0][1],near=match[1][1])

if __name__=='__main__':
 rows=[r for d in sys.argv[1:] for r in diagnose(Path(d))]
 if rows:
  w=csv.DictWriter(sys.stdout,fieldnames=rows[0])
  w.writeheader();w.writerows(rows)
