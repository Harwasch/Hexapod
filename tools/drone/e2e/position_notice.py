"""Suitability notice for simulated DroneTracker results, including historical replays."""

WARNING = "position easier than real"
NOTICE = f"**Simulated DroneTracker · {WARNING}**"


def markdown(text):
    """Keep the warning with each table when a report is copied in sections."""
    lines = text.split("\n")
    result = []
    table = False
    for line in lines:
        now = line.lstrip().startswith("|")
        if now and not table and NOTICE not in result[-2:]:
            result.extend([NOTICE, ""])
        table = now
        result.append(line)
    if NOTICE not in result:
        result[:0] = [NOTICE, ""]
    return "\n".join(result)


def records(rows):
    return [dict(row, positionWarning=WARNING) for row in rows]
