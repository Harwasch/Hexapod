"""A made-up room scanned twice: one box moved, one taken, one corner not filmed again."""
import sys
import numpy as np, open3d as o3d
sys.path.insert(0,'/tmp/ls')
import importlib
L=importlib.import_module(sys.argv.pop(1) if len(sys.argv)>2 else 'latest_state')
rng=np.random.default_rng(1)
def box(lo,hi,step=.03,inside=False):
    vs,fs=[],[];n=0
    for ax in range(3):
        u,w=[i for i in range(3) if i!=ax]
        for side in (0,1):
            a=np.linspace(lo[u],hi[u],max(2,int((hi[u]-lo[u])/step)+1)); b=np.linspace(lo[w],hi[w],max(2,int((hi[w]-lo[w])/step)+1))
            A,B=np.meshgrid(a,b,indexing='ij'); P=np.zeros((A.size,3)); P[:,u]=A.ravel(); P[:,w]=B.ravel(); P[:,ax]=(lo,hi)[side][ax]
            i,j=np.meshgrid(np.arange(len(a)-1),np.arange(len(b)-1),indexing='ij'); q=(i*len(b)+j).ravel()
            T=np.concatenate([np.c_[q,q+1,q+len(b)],np.c_[q+1,q+len(b)+1,q+len(b)]])
            nrm=np.cross(P[T[0,1]]-P[T[0,0]],P[T[0,2]]-P[T[0,0]])[ax]; out=(nrm>0)==(side==1)
            if out==inside: T=T[:,::-1]
            vs.append(P);fs.append(T+n);n+=len(P)
    return np.vstack(vs),np.vstack(fs)
def room(boxes):
    parts=[box((0,0,0),(5,2.5,4),inside=True)]+[box(*b) for b in boxes]
    v=[];f=[];o=[];n=0
    for i,(a,b) in enumerate(parts): v.append(a);f.append(b+n);o+= [i]*len(b);n+=len(a)
    return np.vstack(v),np.vstack(f),np.array(o)
def paint(p,obj,new):
    g=.55+.18*np.sin(p[:,0]*23+p[:,1]*17)*np.sin(p[:,2]*21+p[:,1]*13)+.1*np.sin(p[:,0]*3+p[:,2]*2)
    c=np.c_[g,g*.95,g*.85]
    board=(p[:,2]<.02)&(p[:,0]>3)&(p[:,0]<4.5)&(p[:,1]>1)&(p[:,1]<2)   # a whiteboard, written on anew
    c[(p[:,0]>4.98)&(p[:,2]>1)&(p[:,2]<1.7)]=.7   # blank part of the wall seen closely
    c[board]=.85; ink=board&(np.sin(p[:,0]*(60 if new else 35))*np.sin(p[:,1]*(40 if new else 70))>.45); c[ink]=.15
    return np.clip(c*(1.25 if new else 1)*255,0,255)
def look(at,to):
    z=np.array(to,float)-at; z/=np.linalg.norm(z); x=np.cross(z,(0,1,0)); x/=np.linalg.norm(x); y=np.cross(z,x)
    T=np.eye(4);T[:3,:3]=np.c_[x,y,z];T[:3,3]=at;return T
K=np.array([[150,0,120],[0,150,67.5],[0,0,1.]])
def scan(v,f,targets,new,noise=.004,bad=.01,near=None):
    s=L.scene(v,f); poses=[];depths=[];photos=[];seen=np.zeros(len(f),int)
    for t in np.linspace(0,1,70):
        at=np.array([2.5+1.0*np.cos(5*t),1.5,2+.7*np.sin(5*t)]); tgt=targets(t)
        if near and t>.65: at,tgt=near(t)
        P=look(at,tgt)
        r=s.create_rays_pinhole(o3d.core.Tensor(K),o3d.core.Tensor(np.linalg.inv(P)),240,135)
        h=s.cast_rays(r); z=h['t_hit'].numpy(); ids=h['primitive_ids'].numpy(); ok=np.isfinite(z)
        seen+=np.bincount(ids[ok].astype(int),minlength=len(f))>0
        dirs=r.numpy()[...,3:]; pts=np.where(ok[...,None],r.numpy()[...,:3]+dirs*np.where(ok,z,0)[...,None],0)
        photos.append(paint(pts.reshape(-1,3),None,new).reshape(135,240,3).astype(np.uint8))
        z=np.where(ok,z*(1+rng.normal(0,noise,z.shape)),0); z[rng.random(z.shape)<.15]=0; w=rng.random(z.shape)<bad; z[w]*=rng.uniform(.5,1.5,w.sum())
        poses.append(P);depths.append((z*1000).astype(np.uint16))
    return dict(k=np.repeat(K[None],70,0),pose=np.array(poses),depth=np.array(depths),photo=np.array(photos),full=np.array(1920)),seen
A=((.5,0,.5),(1.1,.6,1.1)); moved=((3.4,0,.4),(4.0,.6,1.0)); taken=((2.2,0,.3),(2.6,.9,.7)); stays=((.3,0,2.6),(1.0,.75,3.6)); corner=((4.3,0,3.2),(4.8,1.2,3.8))
ov,of,oo=room([A,taken,stays,corner]); nv,nf,no=room([moved,stays])   # corner box also taken, but newest never films that corner
import math
around=lambda t:(2.5+2.5*math.cos(9*t+1),.5,2+2*math.sin(9*t+1))
def notcorner(t):
    ang=(9*t+1); ang=math.radians(95+(math.degrees(ang)%255)); return (2.5+2.5*math.cos(ang),.6,2+2*math.sin(ang))
def close(t):
    u=(t-.65)/.35
    if u<.5: z=.8+2.2*u*2; return np.array([4.1,1.2,z]),(5,1.2,z+.01)
    x=3+1.5*(u*2-1); return np.array([x,1.5,.9]),(x+.01,1.5,0)
olds,oseen=scan(ov,of,around,False,near=close); olds.pop('depth'); news,nseen=scan(nv,nf,notcorner,True)
# each model = what its photos saw; newest model randomly loses a fifth in patches
def cut(v,f,seen,lose):
    c=L.triangles(v,f)[0]; keep=seen>=3; cell=np.floor(c/.4).astype(int); key=np.unique(cell,axis=0,return_inverse=True)[1].ravel()
    lost=rng.random(key.max()+1)<lose; return keep&~lost[key],keep
ok,_=cut(ov,of,oseen,0); nk,nsee=cut(nv,nf,nseen,.2)
def biased(p):
    q=p.copy(); far=np.zeros(len(p))
    q[:,0]-=.045*(p[:,0]<.02); q[:,2]+=.06*(p[:,2]>3.98); q[:,1]-=.03*(p[:,1]<.01)
    return q
def warp(p,s):  # a bent scan: the error grows across the room
    return p+s*np.c_[.02*np.sin(p[:,0]*1.2),.0*p[:,1],.03*np.sin(p[:,2]*.9+p[:,0])]
for s in map(float,sys.argv[1:] or ['1']):
    old=dict(v=warp(biased(ov)+rng.normal(0,.007,ov.shape),s),f=of[ok],**olds); new=dict(v=nv+rng.normal(0,.007,nv.shape),f=nf[nk],**news)
    sv,sf=box((1.5,1.0,3.2),(2.5,1.8,3.204)); sf=sf[L.triangles(sv,sf)[1][:,2]>.9]; n_real=len(old['f']); old['f']=np.vstack([old['f'],sf+len(old['v'])]); old['v']=np.vstack([old['v'],sv+rng.normal(0,.003,sv.shape)])
    p=L.triangles(nv,nf)[0]; i=rng.choice(np.flatnonzero((no==0)|(no==2)),6000); p=p[i]; spots=(p+rng.normal(0,.008,p.shape),warp(p,s)+rng.normal(0,.008,p.shape))
    if 1: (np.savez('/tmp/ls/new.npz',**new),np.savez('/tmp/ls/old.npz',**old),np.savez('/tmp/ls/spots.npz',a=spots[0],b=spots[1]))
    r=L.latest(new,old,spots); lab,rep=r[0],r[-1]; fine=r[2] if len(r)==4 else None
    import json; print('warp',s,json.dumps(L.rounded({k:rep[k] for k in rep}),indent=None))
    # truth
    made_up=lab[n_real:]; lab=lab[:n_real]; c,_,ar=L.triangles(ov,of[ok]); o=oo[ok]
    print('  loose sheet: unfilmed %.0f%%, kept %.0f%%; real surface called unfilmed %.2f%%'%(100*(made_up==4).mean(),100*np.isin(made_up,L.KEPT).mean(),100*ar[lab==4].sum()/ar.sum()))
    d=L.nearest(L.scene(nv,nf),None,c)[0]; real_gone=d>.02; wall=~real_gone&(c[:,0]>4.98)&(c[:,2]>1)&(c[:,2]<2.8)&(c[:,1]>.9)&(c[:,1]<1.5); board=(c[:,2]<.02)&(c[:,0]>3.05)&(c[:,0]<4.45)&(c[:,1]>1.05)&(c[:,1]<1.95); true_scene=L.scene(nv,nf)
    for nme,m in (('unchanged',~real_gone),('sharper old wall',wall),('rewritten board',board),('moved box',(o==1)&real_gone),('taken box',(o==2)&real_gone),('unfilmed corner box',(o==4)&real_gone)):
        print(f"  {nme:20s} {ar[m].sum():6.2f} m2 ",' '.join(f"{n} {100*ar[m&(lab==k)].sum()/ar[m].sum():5.1f}%" for k,n in enumerate(L.NAMES)))

    if fine is not None:
        c,_,ar=L.triangles(nv,nf[nk]); w=(c[:,0]>4.98)&(c[:,2]>1)&(c[:,2]<2.8)&(c[:,1]>.9)&(c[:,1]<1.5); bd=(c[:,2]<.02)&(c[:,0]>3.05)&(c[:,0]<4.45)&(c[:,1]>1.05)&(c[:,1]<1.95)
        print(f"  painted from older photos: marked old wall {100*ar[w&fine&(c[:,2]>1.8)].sum()/ar[w&(c[:,2]>1.8)].sum():.1f}%, blank old wall {100*ar[w&fine&(c[:,2]<1.6)].sum()/ar[w&(c[:,2]<1.6)].sum():.1f}%, rewritten board {100*ar[bd&fine].sum()/ar[bd].sum():.1f}% of {ar[bd].sum():.2f} m2, all {100*ar[fine].sum()/ar.sum():.1f}%")
