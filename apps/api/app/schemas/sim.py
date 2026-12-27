"""The physics scene of a place, as tools/sim/worldops_sim/scene.py writes it. Z up, metres.

The web reads the same shape in apps/web/src/scene/simulator/physics/manifest.ts, which is why
the names are the converter's own and not camel case.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class SimBox(BaseModel):
    type: Literal["box"]
    pos: list[float]
    quat: list[float]
    size: list[float]


class SimMesh(BaseModel):
    type: Literal["mesh"]
    vertices: list[float]
    #: Seen from all around (a desk foot), not one surface with padding behind it.
    solid: bool = False


class SimGround(BaseModel):
    type: Literal["hfield"]
    nrow: int
    ncol: int
    pos: list[float]
    size: list[float]
    elevation: list[float]


class SimObject(BaseModel):
    id: str
    movable: bool
    mass: float
    friction: float
    #: Convex solids, each a flat list of x, y, z. As built: the owner's offset is not applied.
    parts: list[list[float]]
    #: The element version these solids match. Another version means its shape changed since.
    version: int


class SimManifest(BaseModel):
    version: Literal[1]
    up: Literal["z"]
    units: Literal["m"]
    shell: list[Annotated[SimBox | SimMesh | SimGround, Field(discriminator="type")]]
    objects: list[SimObject]
    report: dict[str, Any] | None = None
