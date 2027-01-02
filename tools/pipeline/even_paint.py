"""Even out painted patches, each spot held to the colour its photos show."""

from __future__ import annotations

from collections.abc import Callable

from contracts import StageContext


def paint(
    ctx: StageContext,
    command: list[str],
    texture: Callable[[StageContext, list[str]], None],
    measured: float | None,
) -> bool:
    """Stub. True when `atlas.obj` was painted and evened; False to paint the usual way."""
    return False
