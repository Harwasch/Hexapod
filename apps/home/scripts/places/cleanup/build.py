"""An emptying works and a field over the same plot."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from field import movable, supplies
from gear import create
from grade import terrain
from materials import dirt, finish
from mill import bridge, bund, disuse, tank, wall
from planting import grow, silhouettes
from salvage import cover, fence, monitor, sort
from shared.build import Scene, main
from shared.distance import distant


def populate(m, date):
    terrain(m, date)
    wall(m, date)
    if date == "mar":
        tank(m)
        bund(m)
        bridge(m)
        disuse(m)
    elif date == "jul":
        cover(m)
        fence(m)
        sort(m)
        monitor(m)
    else:
        supplies(m, date)
    grow(m, date)
    m.distant = distant(
        m,
        (
            "margin",
            "flowers",
            "drifts",
            "meadow",
            "stones",
            "crown01",
            "crown02",
            "crown03",
            "grape",
        ),
    )


scene = Scene(
    populate, create, dirt, silhouettes, movable, finish=finish, sun=(0.97, 1.285)
)
if __name__ == "__main__":
    main(scene)
