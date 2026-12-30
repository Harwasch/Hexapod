"""The routes asked all day come first, and coming first must not hide another route."""

import re
from collections.abc import Iterator

from fastapi import APIRouter

from app.api.v1 import modeling, scene_library, scenes, tapo
from app.api.v1.router import api_v1

BUSY = (scenes.router, tapo.router, scene_library.router, modeling.router)


def walk(router: APIRouter, prefix: str = "") -> Iterator[tuple[str, set[str], object]]:
    for route in router.routes:
        if (inner := getattr(route, "original_router", None)) is not None:
            yield from walk(inner, prefix + route.include_context.prefix)  # type: ignore[attr-defined]
        elif methods := getattr(route, "methods", None):
            yield prefix + route.path, methods, route.endpoint  # type: ignore[attr-defined]


def pattern(path: str) -> re.Pattern[str]:
    return re.compile(
        re.sub(r"\{[^}:]+(:path)?\}", lambda m: ".+" if m.group(1) else "[^/]+", path)
    )


def test_the_busy_routes_hide_no_other() -> None:
    busy = [row for router in BUSY for row in walk(router)]
    every = [(path.removeprefix(api_v1.prefix), m, e) for path, m, e in walk(api_v1)]
    known = {endpoint for *_, endpoint in busy}
    others = [row for row in every if row[2] not in known]
    assert len(busy) > 40 and len(others) > 200
    for path, methods, _ in others:
        sample = re.sub(r"\{[^}]+\}", "0", path)
        hidden = [p for p, m, _ in busy if m & methods and pattern(p).fullmatch(sample)]
        assert not hidden, path
