"""Insert observation-only taps into a disposable archive of the scored replay."""

import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
src = root / "apps/ios/Modules/DroneTrack/Sources/CTracking"
assert (root / "overlay.py").is_file() and not src.is_symlink()


def before(marker, event, fields):
    global code
    assert code.count(marker) == 1, marker
    expr = fields.split()
    tap = (
        'std::fprintf(stderr,"probe '
        + event
        + " "
        + " ".join(["%.10g"] * len(expr))
        + '\\n",'
        + ",".join("double(" + s + ")" for s in expr)
        + ");\n"
    )
    code = code.replace(marker, tap + marker)


file = src / "Background.hpp"
code = file.read_text()
before(
    "source = submitted;",
    "job",
    "submitted now answer->best.count() answer->best.cells answer->proposed answer->unique()",
)
before("if (!answer.unique()", "transfer", "stamp")
code = code.replace(
    "for (auto &other : answer.others)", "for (auto &other : answer.others) {"
).replace("corroborated = true;", "corroborated = true; }")
before(
    "if (other.cells",
    "other",
    "other.cells norm(other.pose.p-answer.best.pose.p) norm((other.pose.q.inverse()*answer.best.pose.q).v)",
)
before("if (!corroborated)", "second", "corroborated")
before("if (strong(pose)", "view", "pose.count() pose.cells pose.rms m.size()")
before(
    "if (!strong(fit)",
    "best",
    "fit.count() norm(fit.pose.p-answer.best.pose.p) norm((fit.pose.q.inverse()*answer.best.pose.q).v)",
)
before("if (!strong(moved)", "move", "moved.count() moved.cells moved.rms pairs.size()")
before("return carried;", "carried", "carried.position carried.turn")
file.write_text(code)
file = src / "Tracking.cpp"
code = file.read_text()
before("if (points.size() < 12)", "key", "points.size()")
before("if (place::inconsistentScale", "finish", "s->spin.size()")
before(
    "if (!fit.support() || s->drift",
    "fit",
    "time fit.support() fit.cells fit.rms s->drift",
)
before(
    "bool hold = confirming;",
    "quality",
    "time quality error confidence spinSigma range",
)
before(
    "if (extra && fit.count()",
    "veto",
    "s.search->live.size() s.search->winner s.search->reflected",
)
before(
    "if (!flow.count() && !s.search &&",
    "eligible",
    "flow.count() bool(s.search) s.background.veto s.guide.previous.landing",
)
before("auto fixed = lock(candidate->pose", "attempt", "time")
before(
    "if (fixed.cells < 5 || fixed.count()",
    "lock",
    "fixed.count() fixed.cells fixed.rms guess.valid s.guide.age",
)
before("if (s->refind.assisted && hold)", "hold", "hold sure s->refind.agreements")
file.write_text(code)
