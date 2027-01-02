"""Growth habits, in metres. Every shoot is grown separately, including the two ranks of Arundo."""
from math import cos, sin, tau

import numpy as np
from geometry import X,Y,WATER,UP,xy,unit,color
from valley import foot,stream,section


def tuft(m,p,h,kind="sedge",count=13):
    r = m.r
    c = color(r.choice(["697334","938437","788238","536632","89944a"])) * r.uniform(.88,1.15)
    for i in range(count):
        a = r.random()*tau
        g = r.uniform(.52,1.19)*h
        d = r.uniform(.12,.73)
        top = xy(a,d*g,g*(1-d**2*1.47))
        root = p+xy(a,r.uniform(.012,.085)*h,-.023)
        tint = c*r.uniform(.72,1.25) if i%6 else color("c19e5a")
        if kind=="rush":
            m.rod(root,root+xy(a,d*g*.32,g),[.009,.003],tint,3,mat="leaf",caps=False)
        else:
            m.leaf(root,top,.029*h+.007,tint,xy(a,-.09*g,.56*d*g),xy(a+1.57))


def reed(m,p,cut):
    r = m.r
    for i in range(r.randint(8,11)):
        a = i*2.4+r.uniform(-.3,.3)
        b = p+xy(a,r.uniform(.05,.34))
        if min(b[0],b[1],X-b[0],Y-b[1])<.04: continue
        base = foot(*b[:2])-.035*UP
        h = r.uniform(5,6.83)
        u = xy(a,r.uniform(.3,1.6))
        stalk = lambda t: base+t*h*UP+u*t**1.7
        if cut:
            end=base+UP*r.uniform(.13,.28)
            m.rod(base,end,.021,"b49854",6)
            m.rod(end,end+.005*UP,.015,"603a24",6)
            continue
        c = color(r.choice(["81934e","778944","73865a","9da766","95a054","bea05d"]))
        m.tube([stalk(t) for t in (0,.36,.74,1)],[.027,.021,.015,.007],"c6ac64",4,caps=False)
        lean = r.random()*tau
        for j in range(24):
            t = .09+j*.038
            phi = lean + (j%2)*3.14159+r.uniform(-.25,.25)
            length = r.uniform(.55,.86)*(1-.5*max(0,(t-.8)*5))
            d = .84*t-.48+r.uniform(-.2,.16)
            m.leaf(stalk(t),xy(phi,length,d*length),r.uniform(.027,.045),
                   c*r.uniform(.85,1.2) if t>r.uniform(.24,.41) else color("c3a670"),
                   xy(phi,-.04,.24),xy(phi+1.57,1.0,r.uniform(-.49,.55)),steps=4)
        if i%3==1:
            for j in range(10):
                m.leaf(stalk(.97),xy(j*2.4,.112,r.uniform(.38,.66)),.023,
                       "ddc792",xy(j*2.4,.04,.06),xy(j*2.4+1.57))


def tree(m,p,h,kind):
    r = m.r
    willow = kind=="willow"
    shrub = kind=="mulefat"
    c = color({"willow":"859641","cotton":"98ad42","mulefat":"576e3a"}[kind])
    bark = "735643" if willow else "837464"
    for f in range(5 if willow else 5 if shrub else 1):
        a = r.uniform(0,tau)
        height = h*r.uniform(.68,1.12) if f else h
        lean = xy(a,height*(.32 if willow or shrub else .1))
        def point(s):
            return p+lean*s+UP*(height*s-.06)+xy(a+1.57,.047*sin(s*11))
        rad = height*(.024 if not willow else .019)
        m.tube([point(t) for t in (0,.2,.44,.63,.87,1)],
               [rad*z for z in (1,.72,.62,.42,.22,.07)],bark,7,size=(22,94) if not shrub else (8,30))
        branches = 9 if willow else 4 if shrub else 22
        for j in range(branches):
            s = .19+.79*j/branches
            alpha = j*2.4+a+r.uniform(-.43,.43)
            b = point(s)
            out = xy(alpha,r.uniform(.18,.36)*(1.35-s)*height,height*(1-s)*r.uniform(.29,.7))
            q = b+out
            mid = b+out*.54+xy(alpha+1,.12,.04)
            m.tube([b,mid,q],[rad*.45,rad*.19,.01],bark,4,caps=False)
            for l in range(6 if not shrub else 3):
                theta = alpha+2.4*l
                root = mid+(q-mid)*(l/(5 if not shrub else 2))
                dr = xy(theta,r.uniform(.25,.56),r.uniform(-.08,.6)) * (.59 if shrub else 1)
                end = root+dr
                m.rod(root,end,[.014,.004],"74603b",3,caps=False)
                tint = c*r.uniform(.78,1.39)
                count = 16 if not shrub else 10
                starts, tips, widths, hues = [],[],[],[]
                for i in range(count):
                    a1 = theta+2.4*i
                    starts.append(root+dr*((i+1)/count))
                    length = r.uniform(.115,.29)*(.66 if shrub else 1)
                    tips.append(xy(a1,length,r.uniform(-.19,.06) if willow else r.uniform(-.04,.21)))
                    half = length*(.16 if willow else .15 if shrub else .41)
                    widths.append(xy(a1+1.57,half,r.uniform(-.72,.72)*half))
                    hues.append(tint*r.uniform(.78,1.24))
                m.spray(starts,tips,widths,hues)


def bunch(m,p,h):
    r=m.r
    tint=color(r.choice(["817331","718333","bd9b55","829444","969b53","c9a963"]))
    bases, tips, widths, hues=[],[],[],[]
    for j in range(r.randint(8,15)):
        a=j*2.4
        g=h*r.uniform(.54,1.33)
        bases.append(p+xy(a,.06*g,-.022))
        tips.append(xy(a,r.uniform(.17,.79)*g,g))
        widths.append(xy(a+1.57,.018))
        hues.append(tint*r.uniform(.74,1.35))
    m.spray(bases,tips,widths,hues)


def plant(m,date):
    r = m.r
    r.seed(259)
    m.part("fringe")
    for i in range(1820):
        x,y = r.uniform(.18,X-.18),r.uniform(.16,Y-.16)
        d,b = section(x,y)
        if b<.1 or (d<0 and .65<x<12.22 and y>.52 and b>1.22): continue
        p = foot(x,y)
        m.site(p,"tuft")
        bunch(m,p,r.uniform(.1,.47))
    clumps = []
    for side in (1,-1):
        for x in np.linspace(.42,12.53,22):
            y = stream(x)+side*r.uniform(1.09,2.04)
            if .35<y<Y-.35:
                clumps.append(foot(x,y))
    if date in ("mar","jul"):
        for j,p in enumerate(clumps):
            m.part("cane"+str(j//5) if date=="mar" else "stubble")
            m.site(p,"reed")
            reed(m,p,date=="jul")
    if date=="jul":
        m.part("works")
        for p in clumps[::2]:
            base=foot(p[0],p[1]+np.sign(p[1]-stream(p[0]))*.46)
            m.rod(base-.08*UP,base+.61*UP,.087,"d1cfa4",9)
            m.rod(base-.08*UP,base+.94*UP,.016,"956434",4)
            m.box(base+.86*UP+xy(.4,.106),[.101,.003,.062],"df662e",.4)
        for sign in (1,-1):
            pts = [foot(x,stream(x)+sign*1.88) for x in np.arange(.33,12.1,.17)]
            m.tube(pts,.135,"b28c51",9)
            for b in pts[::4]:
                m.rod(b-.16*UP,b+.235*UP,.028,"765036",5)
    if date in ("dec","sim"):
        for j,(x,y,h,kind) in enumerate([
            (2.08,8.08,4.45,"willow"),(6.22,10.05,5.92,"cotton"),
            (9.5,8.45,3.42,"willow"),(1,5.92,1.65,"mulefat"),
            (6.4,8.24,2,"mulefat"),(11.68,10.85,1.74,"mulefat"),
            (2.0,3.22,1.16,"mulefat"),(11.9,6.3,1.55,"mulefat")]):
            m.part(f"keep_{j+1:02}")
            p = foot(x,y)
            m.site(p,kind)
            tree(m,p,h,kind)
        m.part("sedges")
        for i in range(186):
            x = r.uniform(.19,X-.19)
            y = stream(x)+r.choice([-1,1])*r.uniform(1.18,2.1)
            if not .3<y<Y-.3: continue
            p = foot(x,y)
            m.site(p,"sedge")
            tuft(m,p,r.uniform(.45,1.07),"rush" if i%5==2 else "sedge")

