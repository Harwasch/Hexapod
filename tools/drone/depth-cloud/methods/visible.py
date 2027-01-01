import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
from diagnose import read
from range_audit import cast
from pathlib import Path
import sys, numpy as np,json
from collections import Counter
for path in map(Path,sys.argv[2:]):
    cap,frames,stats,zs,_=read(path,sys.argv[1])
    boxes=np.array(json.loads((path/'boxes.json').read_text()))
    total=Counter()
    for t,f in frames.items():
        j=np.arange(f['width']*f['height']); w=f['width'];h=f['height'];l=f['lens']
        rays=np.stack([((j%w+.5)/w-l['cx'])/l['fx'], -((j//w+.5)/h-l['cy'])/l['fy'],-np.ones(len(j))],axis=1)
        scale=np.linalg.norm(rays,axis=1)
        base=np.array(f['metres'],np.float32)*scale
        for tag,camera in [('reg',f['camera']),('actual',dict(position=cap[t][:3],rotation=cap[t][3:7]))]:
            x=base
            a=[cast(boxes,camera,chunk) for chunk in np.array_split(rays,max(1,len(boxes)//50))]
            y=np.concatenate([p[0] for p in a])*scale
            obj=np.concatenate([p[1] for p in a])
            sel=(y<2)&(obj>=0)
            total[tag+' rays']+=int(sum(sel))
            total[tag+' absent']+=int(sum(sel&(x==0)))
            visible=set(obj[sel])
            total[tag+' objects']+=len(visible)
            for key,rel in [('old',f['relative']),('new',stats[t][0][0])]:
                if key=='new': x=np.array([zs.get((t,i),0) for i in j])*scale
                err=2*x*rel+f['bound']
                good=sel&(x>0)&(abs(y-x)<=err)
                total[tag+key+' no hit']+=len(visible-set(obj[good]))
                total[tag+key+' over']+=int(sum(sel&(x-err>y)))
                total[tag+key+' wrong']+=int(sum(sel&(x>0)&~good))
    print(path.name,json.dumps(total))
