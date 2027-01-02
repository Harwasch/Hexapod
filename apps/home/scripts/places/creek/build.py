import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from distance import distant
from gear import create
from materials import dirt, wakes
from plants import plant
from shared.build import Scene, main
from shared.sprigs import silhouettes
from valley import terrain

movable = ("barrow", "basket", "pail", "log", "flat")


def populate(m, date):
    terrain(m)
    plant(m, date)
    if date == "dec":
        m.distant.update(distant(m))


scene = Scene(populate, create, dirt, silhouettes, movable, wakes=wakes)

if __name__ == "__main__":
    main(scene)
