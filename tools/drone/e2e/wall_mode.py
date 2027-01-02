"""Preserve original flight files. Attach the surface treatment to reports."""

import json
import re

import position_notice

MODES = ("same", "own")
SIMULATOR = "f302b3e0a8124de5c92528189163a55ecbfd8cf9"


def option(parser):
    parser.add_argument(
        "--walls",
        choices=MODES,
        default="same",
        help="Use own with --simulator " + SIMULATOR[:9],
    )


def read(path):
    file = path / "walls.json"
    kind = json.loads(file.read_text()) if file.exists() else "same"
    if kind not in MODES:
        raise ValueError(f"Unknown walls at {path}")
    return kind


def record(path, kind):
    if kind not in MODES:
        raise ValueError("Unknown walls")
    file = path / "walls.json"
    if (
        file.exists()
        or (path / "outcome.json").exists()
        or (path / "refs.json").exists()
    ) and read(path) != kind:
        raise ValueError("Use a fresh directory for different walls")
    file.write_text(json.dumps(kind))


def common(folders):
    choices = {read(path) for path in folders}
    if len(choices) != 1:
        raise ValueError("Keep flights with different walls in separate batches")
    return choices.pop()


def label(text, kind):
    # Markdown tables are copied row by row into coordinator comparisons.
    # Keep relative links, flight keys, gate prefixes and delimiters intact.
    rows = text.split("\n")
    table = False
    for i, line in enumerate(rows):
        if line.startswith("|") and line.endswith("|"):
            if not table:
                tag = "Walls"
            elif re.fullmatch(r"[ |:-]+", line):
                tag = "---"
            else:
                tag = kind
            table = True
            rows[i] = line + " " + tag + " |"
        else:
            table = False
            if line.strip():
                rows[i] = line + f" · walls {kind}"
    return position_notice.markdown("\n".join(rows))
