"""The builder's object hints pass validation unchanged and reach the published element."""

import pytest

from agent.analysis_tools import validate

PART = {"pose": [0, 0.4, 0, 0, 0, 0, 1], "size": [0.5, 0.8, 0.5], "color": 0x806040}


def chair(**hints: object) -> dict[str, object]:
    return {"key": "chair", "name": "Desk chair", "stage": "movers", "parts": [PART], **hints}


def test_hints_pass_through_and_unknown_is_left_out() -> None:
    full = validate([chair(**{"class": "chair", "movable": True, "material": "fabric"})])[0]
    assert (full["class"], full["movable"], full["material"]) == ("chair", True, "fabric")
    assert "hinge" not in full
    door = validate(
        [{**chair(), "key": "door", "class": "door", "movable": False, "hinge": "left"}]
    )[0]
    assert door["hinge"] == "left" and door["movable"] is False
    bare = validate([chair(material=None)])[0]
    assert not {"class", "movable", "material", "hinge"} & bare.keys()
    assert validate([full]) == [full]


@pytest.mark.parametrize(
    "bad",
    [{"material": "cardboard"}, {"hinge": "middle"}, {"movable": "yes"}, {"class": ""}],
)
def test_bad_hints_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="hints"):
        validate([chair(**bad)])
