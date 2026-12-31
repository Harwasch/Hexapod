"""Summarize the simulated handheld comparison. Requires Pillow."""

import csv
from pathlib import Path
from statistics import median
import sys

from PIL import Image, ImageDraw, ImageFont


def chart(rows, folder):
    image = Image.new("RGB", (1300, 898), "#10191f")
    draw = ImageDraw.Draw(image)
    white, quiet, mint, gold = "#f6f5f0", "#afbfc7", "#47d3bd", "#ffc16f"

    def label(x, y, text, size=21, colour=white, bold=False):
        font = "DejaVuSans" + ("-Bold" if bold else "") + ".ttf"
        draw.text((x, y), text, fill=colour, font=ImageFont.truetype(font, size))

    label(45, 28, "Simulated", colour=mint, bold=True)
    label(45, 64, "Camera lock from the launch pad", 38, bold=True)
    label(45, 140, "Location", colour=quiet)
    label(259, 140, "Phone path", colour=quiet)
    label(470, 140, "On pad", colour=mint)
    label(870, 140, "Scripted ascent", colour=gold)
    for i, (site, kind, pad, up) in enumerate(rows):
        y = 194 + i * 53
        if not i % 3:
            draw.line((45, y - 12, 1250, y - 12), fill="#415159")
            label(45, y, site, bold=True)
        label(259, y, kind, colour=quiet)
        for x, rate, colour in [(470, pad, mint), (870, up, gold)]:
            draw.rectangle((x, y + 7, x + 270, y + 21), "#293942")
            if rate:
                draw.rectangle((x, y + 7, x + round(rate * 270), y + 21), colour)
            label(x + 285, y, f"{rate:.1%}")
    label(45, 844, "Five seeds    /    100 pad pictures and 500 ascent pictures per path    /    Real DroneTracker", 19, quiet)
    image.save(folder / "spins.png")


def report(source, folder):
    with source.open() as fp:
        records = list(csv.DictReader(fp))
    assert len(records) == 60
    table, bars = [], []
    for site, title in [("aisle", "Factory aisle"), ("centre", "Factory centre"),
                        ("ranch", "Ranch"), ("home", "Home 1")]:
        for i, kind in enumerate(["Plain", "Arm", "Steps"]):
            rows = [r for r in records if r["site"] == site and int(r["kind"]) == i]
            assert {int(r["seed"]) for r in rows} == set(range(2, 7))
            ratios = [float(v) for r in rows for v in r["ratios"].split()]
            pad, ascent = (sum(int(r[k]) for r in rows) for k in ["pad", "ascent"])
            assert len(ratios) == pad + ascent
            bars.append((title, kind, pad / 100, ascent / 500))
            pair = f"{median(ratios):.3f} / {max(ratios):.3f}" if ratios else "—"
            values = [str(median(int(r[key]) for r in rows))
                      for key in ["lidar", "near", "mid", "far", "bearing"]]
            table.append("| " + " | ".join([title, kind, f"{float(rows[0]['seconds']):.1f}",
                         *values, str(pad), str(ascent), pair]) + " |")
    chart(bars, folder)
    (folder / "spins.md").write_text(
        "# Simulated · Phone spin comparison\n\n![Simulated camera lock](spins.png)\n\n"
        "Each row pools seeds 2–6. The counts are usable camera locks from DroneTracker. "
        "The scripted pilot ascends regardless of pad lock, so the ascent is diagnostic. "
        "No guard decisions or surface coverage were measured here. Earlier ScanSim surface "
        "coverage used a stand-in tracker.\n\n"
        "| Pad | Spin | Seconds | LiDAR | Tri ≤5 m | Tri 5–15 m | Tri >15 m | Direction only | Pad /100 | Ascent /500 | Median / max error ÷ bound |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n"
        + "\n".join(table) + "\n\n"
        "Point counts are medians of launch projections in unique 8-pixel bins. "
        "LiDAR takes precedence, then triangulated points, then directions without depth. "
        "Projection cannot prove visibility. The error ratio uses the three-sigma position "
        "bound at picture time. A dash means no lock.\n\n"
        "At 10 Hz the drone spends 2 s at 6 cm, rises at 0.4 m/s to 1.50 m and holds "
        "there for the balance of 10 s. See DroneTrack's README for assumptions.\n"
    )


if __name__ == "__main__":
    report(Path(sys.argv[1]), Path(sys.argv[2]))
