"""Places no photo pair and no LiDAR gave depth, filled from a photo-only model's guess."""

from __future__ import annotations

from contracts import StageContext


class Guesser:
    """Stub: nothing is guessed and nothing is filled."""

    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx

    def start(self) -> None:
        """Begin guessing beside the photo depth; returns at once."""

    def fill(self, measured: float | None, threads: int = 1) -> None:
        """Fill the depth maps in the work directory in place."""
