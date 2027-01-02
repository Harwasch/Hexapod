"""How each pilot process ended. A flight of a pilot that crashed is never a result.

`batch.fly` writes the code next to the flight, even when outcome.json is complete:
a crash at the end means memory was already wrong earlier. Flights from before this
record have no code. Summaries name them instead of guessing.
"""


def record(folder, code, note=""):
    (folder / "exit").write_text(f"{code}\n{note}")


def code(folder):
    path = folder / "exit"
    if not path.exists():
        return None
    return int(path.read_text().split()[0])


def stopped(folder):
    return code(folder) in (124, 137, 143, -9, -15, -2, 130)


def invalid(folder):
    value = code(folder)
    if stopped(folder):
        return f"NO RESULT · pilot stopped with code {value}"
    return f"INVALID · pilot ended with code {value}" if value else None


def check(folder):
    if why := invalid(folder):
        raise ValueError(f"{why} in {folder}")


def split(folders):
    """Separate usable flights from those of a pilot that failed."""
    folders = list(folders)
    return [f for f in folders if not invalid(f)], [f for f in folders if invalid(f)]


def tables(folders):
    """Shown in every summary, so an unrecorded ending is never read as a clean one."""
    folders = [f for f in folders if f.is_dir()]
    bad = [f for f in folders if invalid(f) and not stopped(f)]
    incomplete = [f for f in folders if stopped(f)]
    unknown = [f.name for f in folders if code(f) is None]
    lines = []
    if incomplete:
        lines += ["", "## Stopped flights", "",
                  *(f"- {f.name} · {invalid(f)}" for f in incomplete), ""]
    if bad:
        lines += [
            "",
            "## INVALID flights",
            "",
            "The pilot process failed. Their numbers are left out.",
            "",
            *(f"- {f.name} · {invalid(f)}" for f in bad),
            "",
        ]
    if unknown:
        lines += ["", "Exit code not recorded: " + ", ".join(unknown), ""]
    return lines
