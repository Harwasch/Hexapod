"""One place, many scenes: requests and replies of the scene placement endpoints."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat

from app.schemas.base import CamelModel
from app.schemas.scene import ScanRead

Placement = Literal["locked", "relocalized", "hand", "approximate"]


class ScenePose(CamelModel):
    """Set (`set`) or move by (`adjust`) a scene's pose in the place frame, by hand.

    For `set`, x, y, z and yaw are the pose of the scene's first scan origin. For
    `adjust`, they are a shift and a turn about that origin. Metres and degrees.
    """

    mode: Literal["set", "adjust"] = "set"
    x: FiniteFloat = Field(ge=-2000, le=2000)
    y: FiniteFloat = Field(ge=-2000, le=2000)
    z: FiniteFloat = Field(ge=-2000, le=2000)
    yaw_deg: FiniteFloat = Field(ge=-360, le=360)
    uncertainty_m: FiniteFloat = Field(gt=0, le=1000)
    uncertainty_deg: FiniteFloat = Field(gt=0, le=180)


class PlacementBatch(CamelModel):
    batch: UUID
    reason: str
    moves: list[dict[str, Any]]
    merged: list[dict[str, Any]]
    compared: list[dict[str, Any]] = Field(default_factory=list)


class PlaceSceneRead(CamelModel):
    scene_group: UUID
    main: bool
    placement: Placement
    uncertainty_m: float | None
    uncertainty_deg: float | None
    scans: list[ScanRead]


class PlaceLinkRead(CamelModel):
    a_scan_id: UUID
    b_scan_id: UUID
    kind: Literal["vision", "start", "relocalized"]
    sigma_m: float
    sigma_deg: float


class PlacementBatchRead(CamelModel):
    batch: UUID
    reason: str
    created_at: datetime


class PlaceScenes(CamelModel):
    scenes: list[PlaceSceneRead]
    links: list[PlaceLinkRead]
    batches: list[PlacementBatchRead]
