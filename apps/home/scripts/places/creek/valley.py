"""The same carved terrain and cobbles under all four states."""
from math import floor, tau

import numpy as np

from geometry import UP, X, Y, WATER, color, xy

NX, NY = 104, 96


def smooth(t):
    a = np.clip(t, 0., 1.)
    return a*a*(3-2*a)


def stream(x):
    return 3.04 + .446*x + 1.42*np.sin(x*.57 - .22) + .12*np.sin(x*1.43)


def section(x,y):
    s = y-stream(x)
    width = 1.35 + .21*np.sin(1.7*x) + .12*np.sin(y*2.7+x) + .07*np.cos(5*x-y)
    return s, abs(s)-width


def elevation(x,y):
    s, d = section(x,y)
    rock = .5*np.sin(4*x+2*y)+.19*np.cos(7*y-x)+.31*np.sin(y*13+x*15)
    pool = -.4 + .034*(1+rock) + .085*(1+np.cos(x*1.67))
    z = WATER + pool*(1-smooth((d+.98)/.98))
    cut = smooth(.45 + np.sin(.93*x)*.55) * (s>0)
    bluff = .76+.36*np.sin(y*1.5+x*.29)+.21*rock
    ridge = (s>0)*bluff*smooth((d-.24)/2.4)
    rise = smooth(d/(1.15-.83*cut))
    return z + rise*(-WATER+ridge+.18*cut+.08*rock*(1-rise))


iy, ix = np.mgrid[0:NY+1,0:NX+1]
gx, gy = X*ix/NX, Y*iy/NY
bed = elevation(gx,gy)


def ground(x,y):
    """Sample the actual two triangles, including on steep umbilical roots."""
    i,j = np.clip(x*NX/X,0,NX-.00001),np.clip(y*NY/Y,0,NY-.00001)
    a,b = np.floor(i).astype(int), np.floor(j).astype(int)
    u,v = i-a,j-b
    z00,z10,z01,z11 = bed[b,a],bed[b,a+1],bed[b+1,a],bed[b+1,a+1]
    return z00+(z10-z00)*u+(z01-z00)*v+np.maximum(u+v-1,0)*(z00+z11-z01-z10)


def foot(x,y):
    return np.array([x,y,float(ground(x,y))])


def terrain(m):
    m.part("rug")
    m.chart(np.stack([gx,gy,bed],axis=-1),"bb9569","land")
    # The four raw edges of the soil section.
    m.part("section")
    for p in (np.c_[gx[0],gy[0],bed[0]],np.c_[gx[:, -1],gy[:, -1],bed[:,-1]],
              np.c_[gx[-1],gy[-1],bed[-1]][::-1],np.c_[gx[:,0],gy[:,0],bed[:,0]][::-1]):
        bottom = p.copy()
        bottom[:,2] = -1.24
        m.chart([bottom,p],"62442e","cut")
    m.part("water")
    # Submerged geometry is retained in the cross section. Cycles sees through the
    # surface, so the opaque renderer can display the cobble bed on it.
    for i in range(104):
        xs = np.array([i,i+1])*X/104
        m.chart([np.c_[xs,np.clip(stream(xs)+a,0,Y),np.full(2,WATER)] for a in (-2.14,2.14)],
                "669d99","pool")
    m.part("stones")
    m.r.seed(82643)
    r = m.r
    stones = []
    for i in range(970):
        x = r.uniform(.15,X-.15)
        d = r.choice([-1,1])*r.uniform(.32,2.25)
        y = stream(x)+d
        a = r.uniform(.12,.38) if i<95 else r.uniform(.04,.147)
        if min(x,y,X-x,Y-y)<a or any((x-u)**2+(y-v)**2<(.86*(a+b))**2 for u,v,b in stones):
            continue
        p = foot(x,y)
        if p[2]<WATER-.1 or p[2]>.04: continue
        stones.append((x,y,a))
        m.site(p,"stone")
        c = color(r.choice(["aea391","988b7e","786757","b5a581","666664","827b6e"]))
        m.ball(p,[a,a*r.uniform(.61,.9),a*r.uniform(.43,.88)],c,7 if a>.16 else 5,
               5 if a>.16 else 3,r.random()*tau,"stone",.19)

