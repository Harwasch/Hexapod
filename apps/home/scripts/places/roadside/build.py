"""Seeded roadside. Only Today and evening share geometry."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gear import create
from highway import coneline, terrain, truck
from materials import dirt, finish, pavement
from planting import meadow
from shared.build import Scene, main
from shared.distance import distant
from shared.meadow import silhouettes
from work import equipment, movable


def populate(m, date):
    terrain(m, date)
    if date != "mar":
        coneline(m, date)
    if date == "jul":
        truck(m)
    equipment(m, date)
    meadow(m, date)
    m.distant = distant(
        m,
        (
            "flowers",
            "drifts",
            "meadow",
            "margin",
            "stones",
            "crown01",
            "crown02",
        ),
    )


scene = Scene(
    populate, create, dirt, silhouettes, movable, pavement=pavement, finish=finish
)

if __name__ == "__main__":
    main(scene)
