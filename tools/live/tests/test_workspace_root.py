from pathlib import Path

from agent.workspace import repo_root


def test_repo_root_four_levels_up_in_a_checkout() -> None:
    assert repo_root(Path("/a/b/tools/live/agent/workspace.py")) == Path("/a/b")


def test_repo_root_clamps_for_the_shallow_modal_copy() -> None:
    # Modal mounts the package at /root/agent; importing must not raise IndexError.
    assert repo_root(Path("/root/agent/workspace.py")) == Path("/")
