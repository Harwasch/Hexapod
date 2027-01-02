"""Depth once more, with looser partner photos, for the photos that got little of it.

OpenMVS matches each photo with partners it picks by shared points, and wants some angle
between them. A photo of a bare wall, or one taken while turning on the spot, has few that
qualify and ends with depth on a small part of it. Those photos alone get a second run that
takes any partner angle and up to `COUNT` partners. Everywhere else the strict rule stays: on
photos it already serves well, the loose one only adds noise.

Maps that are there are read, not estimated again, so only the poor ones are set aside. If the
second run fails they are put back and the build goes on as it would have without this step.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import fill_depth
from contracts import StageContext

#: A photo with depth on less than this share of it has little. Half of what the typical
#: photo had where this was measured.
LITTLE = 0.2
#: With fewer such photos than this share of the scan, the second run is not worth its wait:
#: it took 3.4 minutes for 1 photo of 220.
FEW = 0.02
#: OpenMVS's own names for the limits that turn partners away, and what they become.
LIMITS = {"Min Angle": "0", "View Min Score": "0.2"}
COUNT = 12
CONFIG = "partners.cfg"


def maps(dense: Path) -> list[Path]:
    """The photo depth maps of a work directory."""
    return sorted(p for p in dense.glob("depth*.dmap") if not p.name.endswith(".geo.dmap"))


def loosened(text: str) -> str:
    """OpenMVS's own densify settings with `LIMITS` in them."""
    for title, value in LIMITS.items():
        text, found = re.subn(
            rf"^(\s*{re.escape(title)}\s*=).*$", rf"\g<1> {value}", text, flags=re.MULTILINE
        )
        if found != 1:
            raise ValueError(f"this OpenMVS has no single {title!r} setting")
    return text


def again(ctx: StageContext, estimate: list[str]) -> list[str]:
    """Run `estimate` again for the photos with little depth.

    Returns the arguments the fusing run needs too, because it picks partners anew; none when
    nothing was changed.
    """
    dense, aside = ctx.work_dir, ctx.work_dir / "little-depth"
    every = maps(dense)
    poor = [p for p in every if float((fill_depth.read_dmap(p).depth > 0).mean()) < LITTLE]
    if not poor or len(poor) < FEW * len(every):
        ctx.log(f"more partners: not needed, {len(poor)} of {len(every)} photos have little depth")
        return []
    shutil.rmtree(aside, ignore_errors=True)
    aside.mkdir()
    extra = ["--dense-config-file", CONFIG, "--number-views", str(COUNT)]
    try:
        config = dense / CONFIG
        if not config.exists():
            # It writes its settings where there are none before it looks for the scene, and
            # then stops with an error because there is no such scene.
            try:
                ctx.run(["DensifyPointCloud", "none.mvs", "--dense-config-file", CONFIG])
            except subprocess.CalledProcessError:
                ctx.log("more partners: settings written")
        config.write_text(loosened(config.read_text()))
        for path in poor:
            path.replace(aside / path.name)
        ctx.run([*estimate, *extra])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        ctx.log(f"more partners: not possible here, keeping the depth there is: {error!r}"[:500])
        for path in aside.iterdir():
            path.replace(dense / path.name)
        return []
    # A photo the second run skipped keeps the little it had.
    lost = [p for p in aside.iterdir() if not (dense / p.name).exists()]
    for path in lost:
        path.replace(dense / path.name)
    report = {"photos": len(every), "little": len(poor), "kept": len(lost)}
    ctx.log(f"more partners: {json.dumps(report)}")
    return extra
