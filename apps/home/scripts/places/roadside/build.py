"""Seeded roadside. Only Today and evening share geometry."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gear import create
from highway import terrain, truck
from materials import dirt, pavement
from planting import meadow, silhouettes
from shared.build import Scene, main
from work import equipment, movable


def populate(m, date):
    terrain(m, date)
    if date in ("dec", "jul"):
        truck(m)
    equipment(m, date)
    meadow(m, date)


scene = Scene(populate, create, dirt, silhouettes, movable, pavement=pavement)

if __name__ == "__main__":
    main(scene)
