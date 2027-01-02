"""Run with hwpy. Folder holds only disposable intermediates and hash-checked CC0 scans."""
import argparse
from pathlib import Path

import numpy as np

from atlas import atlas
from exporter import export,normals
from geometry import Model
from plants import plant
from valley import terrain


def build(folder,out,date):
    m = Model()
    terrain(m)
    plant(m,date)
    n = normals(m)
    sun = np.maximum(0,n @ [-.73,-.26,.62])
    light = (.64+.16*n[:,2]+sun*.49)[:,None]
    uv,pic = atlas(m,folder,date,1.,light)
    export(m,out/(date+".mesh"),uv)
    pic.save(out/(date+"-2048.webp"),quality=84)
    if date=="dec":
        from PIL import ImageEnhance
        ImageEnhance.Brightness(pic).enhance(.66).save(out/"eve-2048.webp",quality=84)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("dates",nargs="*")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    for date in args.dates or ("mar","jul","dec","sim"):
        build(args.folder,args.out,date)
    gear=Model()
    gear.part("cplug")
    gear.ball(np.zeros(3),[.067,.067,.067],"866137")
    export(gear,args.out/"gear.mesh",normals=normals(gear))
