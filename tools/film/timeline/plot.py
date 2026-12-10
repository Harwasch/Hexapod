"""Top-down QA plot of the film timeline: robot root path, pulls, cameras per chapter.

    hwpy tools/film/timeline/plot.py <out.png>
"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).parent / "out"
tl = json.loads((HERE / "timeline.json").read_text())
world = json.loads((HERE / "world.json").read_text())
frames = tl["frames"]
COLORS = {
    "opening": "#444",
    "descent": "#1f77b4",
    "chase": "#d62728",
    "overview": "#2ca02c",
    "map": "#9467bd",
    "end": "#8c564b",
}


def panel(ax, title, box, crop_cams=("wide", "tall")):
    s = world["swath"]
    ax.add_patch(
        plt.Rectangle(
            (s["x0"], s["y0"]), s["x1"] - s["x0"], s["y1"] - s["y0"], fill=False, ec="#aa8", lw=1
        )
    )
    for o in world["oaks"]:
        ax.add_patch(plt.Circle(o["pos"][:2], o["radius"], color="#7a8a4a", alpha=0.35, lw=0))
    bx = [b["pos"][0] for b in world["broom"]]
    by = [b["pos"][1] for b in world["broom"]]
    ax.scatter(bx, by, s=3, c="#c9a227", label="broom", zorder=2)
    for ch in COLORS:
        fr = [f for f in frames if f["chapter"] == ch]
        rx = [f["robot"]["root"][0] for f in fr]
        ry = [f["robot"]["root"][1] for f in fr]
        ax.plot(rx, ry, "-", c=COLORS[ch], lw=1.2, alpha=0.8, zorder=3)
        for crop, marker in zip(crop_cams, ("o", "^")):
            cx = [f["camera"][crop]["pos"][0] for f in fr]
            cy = [f["camera"][crop]["pos"][1] for f in fr]
            ax.scatter(cx, cy, s=6, c=COLORS[ch], marker=marker, zorder=4, label=f"{ch} cam {crop}")
    chase = next(c for c in tl["chapters"] if c["name"] == "chase")
    end = chase["start"] + chase["frames"]
    for p in tl["pulls"]:
        if p["reachStart"] <= end:
            b = world["broom"][p["plant"]]
            ax.scatter(*b["pos"][:2], s=40, facecolors="none", edgecolors="k", zorder=5)
    ax.set_xlim(box[0], box[1])
    ax.set_ylim(box[2], box[3])
    ax.set_aspect("equal")
    ax.set_title(title)
    ax.set_xlabel("x east (m, Blender)")
    ax.set_ylabel("y north (m, Blender)")


fig, axes = plt.subplots(1, 3, figsize=(24, 9))
panel(axes[0], "Whole film: cameras (o wide, ^ tall)", (-140, 120, -420, 80))
panel(axes[1], "Swath: root path and overview cameras", (-75, 75, -180, 70))
panel(axes[2], "Chase: root path, pulls (circled), cameras", (-61, -48, -58, -49))
h, lab = axes[0].get_legend_handles_labels()
seen = {}
for hh, ll in zip(h, lab):
    seen.setdefault(ll, hh)
axes[0].legend(seen.values(), seen.keys(), fontsize=7, loc="lower left")
fig.tight_layout()
out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(out, dpi=90)
print(out)
