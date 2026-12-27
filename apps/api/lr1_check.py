"""Read-only: the new matcher on LR1's real scans, and on other places as negatives. Numbers only."""
import json, os, time, urllib.request
import numpy as np
from app.services import place_graph as g
from app.services.relocalize import View, agree, apply, place_fit, solve

LR1 = "c559754e-a6d6-445a-b10c-8f9d818f7659"
NAMES = {"b27181cb": "new", "128f6875": "A", "2afd704a": "B"}

def get(path):
    r = urllib.request.Request(os.environ["API"] + "/api/v1/scenes" + path, headers={"Authorization": "Bearer " + os.environ["TOKEN"]})
    with urllib.request.urlopen(r, timeout=60) as f:
        return f.read()

def scans(place):
    out = {}
    for e in json.loads(get(f"/{place}/snapshot"))["elements"]:
        if e["layer"] == "photo" and e["class"] == "keyframe":
            try:
                out.setdefault(e["id"].split(":")[1], []).append(View.read(e["pose"], get(f"/{place}/previews/{e['version']}")))
            except ValueError:
                pass
    return out

def show(name, live, refs):
    t = time.perf_counter(); fit = agree(live, refs); s = time.perf_counter() - t
    if fit is None:
        return print(f"{name}: none, {s:.1f} s", flush=True)
    mid = np.mean([v.pose[:3] for v in live], 0)[None]
    print(f"{name}: automatic {fit.automatic} {({k: round(v, 3) for k, v in fit.stats.items()})} yaw {np.degrees(g.yaw(fit.transform)):.2f} moves its middle {np.linalg.norm(apply(fit.transform, mid) - mid):.3f} m, {s:.1f} s", flush=True)

own = scans(LR1)
named = {NAMES[k[:8]]: v for k, v in own.items() if k[:8] in NAMES}
print({k: len(v) for k, v in named.items()})
new, A, B = named["new"], named["A"], named["B"]
show("new vs A", new, A); show("new vs B", new, B); show("A vs B (should barely move)", A, B)
show("start: first 3 new vs 12 of A", new[:3], A[:7] + A[-5:])
show("start: first 6 new vs A+B", new[:6], A + B)
places = [p["id"] for p in json.loads(get("")) if p["id"] != LR1]
done = 0
for p in places:
    if done >= 8:
        break
    try:
        others = scans(p)
    except Exception as e:
        print("skipped a place:", type(e).__name__); continue
    for n, v in enumerate(others.values()):
        if len(v) >= 5:
            done += 1; show(f"NEGATIVE place {done} scan {n} ({len(v)} photos) vs new", v[:40], new); show(f"NEGATIVE place {done} scan {n} vs A", v[:40], A)
            break
