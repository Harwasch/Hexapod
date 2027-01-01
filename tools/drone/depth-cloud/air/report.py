import csv,math,os
from pathlib import Path
import numpy as np
a=Path(os.environ['A']);r=Path(os.environ['R'])
def table(rows):
 print('| Prefix | Band m | Reads | Per picture | P50 | P90 | P99 | P99.9 | Max | Outside | per 1,000 |')
 print('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
 for name,path in rows:
  q=list(csv.DictReader(open(path)))
  n=len(set((p['site'],p['t']) for p in q))
  for tag in ['old','new']:
   x,y,rho,limit=np.asarray([[float(p[c]) for c in (tag,'registered','originalRel' if tag=='old' else 'rel','bound')] for p in q if float(p[tag])>0]).T
   for band,lo,hi in [('all',0,np.inf),('0–1',0,1),('1–2',1,2),('2–4',2,4),('4+',4,np.inf)]:
    k=(y>=lo)&(y<hi);m=sum(k)
    if not m: continue
    bad=sum((abs(x-y)>2*rho*x+limit)&k)
    e=np.percentile(abs(x[k]/y[k]-1)*100,[50,90,99,99.9,100])
    print('|',name,tag,'|',band,'|',m,'|',round(m/n,2),'|',' | '.join(f'{p:.2f}' for p in e),'|',bad,'|',round(1000*bad/m,3),'|')
table([(name,a/('restored'+suffix+'.csv')) for name,suffix in [('1–8','1'),('9–16','9'),('17–24','17'),('Ranch 9','ranch-9'),('Factory 4','factory-4')]])
