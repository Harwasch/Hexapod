# /// script
# requires-python = ">=3.11"
# dependencies = ["modal==1.6.2"]
# ///
"""Render the hillside film on Modal GPUs, resumably, inside a budget.

    uv run tools/film/render/cli.py smoke                     # 1 cube frame: is the GPU stack alive?
    uv run tools/film/render/cli.py bench                     # 1 wide + 1 tall hillside frame, final settings
    uv run tools/film/render/cli.py bench --scene proxy --gpu L40S   # GPU price/performance comparison
    uv run tools/film/render/cli.py forecast                  # measured s/frame x frames x price
    uv run tools/film/render/cli.py stills wide:120 tall:300  # look-test stills
    uv run tools/film/render/cli.py stills --scene urban urban_wide:1 urban_tall:1   # the urban still
    uv run tools/film/render/cli.py frames --dry-run          # the full film (needs its own approval)
    uv run tools/film/render/cli.py download [--masters]      # frames and stills to ~/.cache/hex-film
    uv run tools/film/render/cli.py spend                     # this film's spend from `modal billing report`

Every launch passes the budget gate: forecast + spend to date must stay under --cap (default $5).
`--allow-over` is for the coordinator only, after Harrison approves a bigger run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import plan
import settings

CACHE = Path.home() / ".cache/hex-film"
STATE = CACHE / "render"
LEDGER = STATE / "ledger.jsonl"
BENCH = STATE / "bench.json"
UPLOADED = STATE / "uploaded.json"
TIMELINE = HERE.parent / "timeline/out/timeline.json"
SPEND_SINCE = "2026-12-10"  # the film's first Modal run
DEFAULT_GPU = "L40S"  # cheapest per hillside frame and fastest; see README.md


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------- Modal's published rates and billed spend ----------


def modal_cli(*args: str) -> str:
    return subprocess.run(
        [sys.executable, "-m", "modal", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def rates() -> dict[str, Any]:
    return json.loads(modal_cli("billing", "rates", "--json"))


def hourly(gpu: str) -> float:
    from render_app import CPU, MEM_MIB

    return plan.hourly_usd(rates(), gpu, CPU, MEM_MIB / 1024)


def billed() -> dict[str, float]:
    # An end date in the future makes the report include the current, partial hour.
    end = (now() + timedelta(days=1)).date().isoformat()
    rows = json.loads(
        modal_cli(
            "billing",
            "report",
            "--start",
            SPEND_SINCE,
            "--end",
            end,
            "-r",
            "h",
            "--json",
        )
    )
    return plan.billed_by_app(rows)


def read_ledger() -> list[dict[str, Any]]:
    if not LEDGER.exists():
        return []
    return [
        json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()
    ]


def write_ledger(runs: list[dict[str, Any]]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text("".join(json.dumps(r) + "\n" for r in runs))


def spent() -> float:
    # Billing can lag a run by minutes; trust it for runs that ended over 15 minutes ago.
    covered = now() - timedelta(minutes=15)
    return plan.spend_to_date(billed(), read_ledger(), covered)


# ---------- volume ----------


def volume():
    from render_app import volume

    return volume


def listdir(prefix: str) -> list[Any]:
    """Files under `prefix` on the volume; none when the directory does not exist yet."""
    import modal

    try:
        return volume().listdir(prefix, recursive=True)
    except (FileNotFoundError, modal.exception.NotFoundError):
        return []


def existing(prefix: str) -> set[str]:
    """Finished 8-bit PNGs under `prefix` on the volume, as keys relative to it."""
    entries = listdir(prefix)
    return {
        e.path.removeprefix(prefix + "/") for e in entries if e.path.endswith(".png")
    }


def blend_path(scene: str = "hillside") -> Path:
    return CACHE / "blend" / settings.SCENES[scene]["blend"]


def upload(force: bool = False, scene: str = "hillside") -> None:
    """Upload the .blend and its assets to cache/ on the volume; only files that changed."""
    blend = blend_path(scene)
    if not blend.exists():
        raise SystemExit(
            f"{blend} does not exist yet (build it first; tools/film/README.md)"
        )
    done = {} if force or not UPLOADED.exists() else json.loads(UPLOADED.read_text())
    todo = {}
    for sub in ("blend", "assets"):
        for path in sorted((CACHE / sub).rglob("*")):
            if path.is_file() and not path.name.endswith((".part", ".blend1")):
                rel = str(path.relative_to(CACHE))
                stamp = [path.stat().st_size, path.stat().st_mtime_ns]
                if done.get(rel) != stamp:
                    todo[rel] = (path, stamp)
    if not todo:
        print("upload: volume already has the current .blend and assets")
        return
    mb = sum(p.stat().st_size for p, _ in todo.values()) / 1e6
    print(f"upload: {len(todo)} files, {mb:.0f} MB")
    with volume().batch_upload(force=True) as batch:
        for rel, (path, _) in todo.items():
            batch.put_file(str(path), f"cache/{rel}")
    done.update({rel: stamp for rel, (_, stamp) in todo.items()})
    STATE.mkdir(parents=True, exist_ok=True)
    UPLOADED.write_text(json.dumps(done, indent=1))


# ---------- launch ----------


def launch(
    tasks: list[dict[str, Any]],
    gpu: str,
    s_per_task: float | None,
    args: argparse.Namespace,
    detach: bool = False,
    unmeasured_timeout_s: int = 1800,
) -> list[Any]:
    """Gate the budget, then render the tasks (one per frame) on at most MAX_GPUS GPUs."""
    if not tasks:
        print("nothing to render: every frame already exists")
        return []
    import modal
    from render_app import app, render

    timeout = plan.task_timeout_s(s_per_task, unmeasured_timeout_s)
    # Unmeasured work is priced at its timeout: the most it can cost.
    per_task = s_per_task if s_per_task is not None else timeout
    rate = hourly(gpu)
    forecast = plan.forecast_usd(len(tasks), per_task, rate)
    so_far = spent()
    print(
        f"launch: {len(tasks)} frames on {gpu} at ${rate:.3f}/h, "
        f"{'measured' if s_per_task else 'worst case'} {per_task:.0f} s/frame, timeout {timeout} s; "
        f"forecast ${forecast:.2f}, spent ${so_far:.2f}, cap ${args.cap:.2f}"
    )
    plan.gate(forecast, so_far, args.cap, args.allow_over)
    runs = read_ledger()
    entry = {
        "cmd": args.cmd,
        "gpu": gpu,
        "frames": len(tasks),
        "forecast_usd": round(forecast, 4),
    }
    entry |= {"started": now().isoformat(), "ended": None, "app_id": None}
    results: list[Any] = []
    fn = render.with_options(gpu=gpu, timeout=timeout, max_containers=plan.MAX_GPUS)
    with modal.enable_output(), app.run(detach=detach):
        entry["app_id"] = app.app_id
        write_ledger([*runs, entry])
        for r in fn.map(tasks, return_exceptions=True, order_outputs=False):
            results.append(r)
            print("  ", r if isinstance(r, Exception) else json.dumps(r))
    entry["ended"] = now().isoformat()
    write_ledger([*runs, entry])
    failed = [r for r in results if isinstance(r, Exception)]
    print(
        f"done: {len(results) - len(failed)} ok, {len(failed)} failed; app {entry['app_id']}"
    )
    return results


def fetch(remote: str, local: Path) -> None:
    local.parent.mkdir(parents=True, exist_ok=True)
    tmp = local.with_name(local.name + ".part")
    with tmp.open("wb") as f:
        volume().read_file_into_fileobj(remote, f)
    tmp.replace(local)


def blend_task(
    crop: str, frame: int, out: str, scene: str = "hillside", **extra: Any
) -> dict[str, Any]:
    return {
        "scene": "blend",
        "blend": f"cache/blend/{settings.SCENES[scene]['blend']}",
        "local_cache": str(CACHE),
        "crop": crop,
        "frame": frame,
        "out8": out,
        "out16": out.replace("/", "16/", 1),
        **extra,
    }


def bench_record() -> dict[str, Any]:
    return json.loads(BENCH.read_text()) if BENCH.exists() else {}


def measured(gpu: str, crop: str | None = None) -> float | None:
    """Measured seconds per frame on `gpu` for the hillside scene (slowest crop if none given)."""
    rec = bench_record().get(gpu, {}).get("blend", {})
    vals = [v["task_s"] for c, v in rec.items() if crop in (None, c)]
    return max(vals) if vals else None


def chapters(path: Path) -> list[plan.Chapter]:
    if not path.exists():
        raise SystemExit(
            f"{path} does not exist yet (the timeline agent writes it); pass --timeline"
        )
    return plan.load_chapters(json.loads(path.read_text()))


# ---------- commands ----------


def cmd_smoke(args: argparse.Namespace) -> None:
    out = f"smoke/{args.gpu}_{args.scene}.png"
    task = {
        "scene": args.scene,
        "crop": "wide",
        "frame": 24,
        "samples": args.samples,
        "out8": out,
    }
    task |= {"out16": out.replace("/", "16/", 1), "device": args.device, "force": True}
    # The stand-in scenes are small: 10 minutes is far past their render time.
    for r in launch([task], args.gpu, None, args, unmeasured_timeout_s=600):
        if not isinstance(r, Exception):
            fetch(out, STATE / out)
            print(f"smoke image: {STATE / out}")


def cmd_bench(args: argparse.Namespace) -> None:
    if args.scene == "blend":
        upload()
        frame = args.frame
        if frame is None:
            chs = [c for c in chapters(args.timeline) if not c.hold]
            longest = max(chs, key=lambda c: c.frames)
            frame = longest.start + longest.frames // 2
        tasks = [
            blend_task(c, frame, f"bench/{args.gpu}/{c}_{frame:04d}.png", force=True)
            for c in ("wide", "tall")
        ]
    else:
        frame = args.frame or 24
        tasks = []
        for c in ("wide", "tall"):
            out = f"bench/{args.gpu}/{args.scene}_{c}.png"
            tasks.append(
                {
                    "scene": args.scene,
                    "crop": c,
                    "frame": frame,
                    "out8": out,
                    "out16": out.replace("/", "16/", 1),
                }
            )
            tasks[-1]["force"] = True
    small = 600 if args.scene == "proxy" else 1800
    results = launch(tasks, args.gpu, None, args, unmeasured_timeout_s=small)
    rec = bench_record()
    rate = hourly(args.gpu)
    by_key = {r["key"]: r for r in results if not isinstance(r, Exception)}
    for task in tasks:
        r = by_key.get(task["out8"])
        if r is None:
            continue
        r |= {
            "frame": frame,
            "usd_per_frame": round(r["task_s"] * rate / 3600, 5),
            "date": now().isoformat(),
        }
        rec.setdefault(args.gpu, {}).setdefault(args.scene, {})[task["crop"]] = r
        fetch(task["out8"], STATE / task["out8"])
        print(
            f"{args.gpu} {args.scene} {task['crop']}: {r['task_s']} s/frame (render {r['render_s']} s), ${r['usd_per_frame']}/frame"
        )
    STATE.mkdir(parents=True, exist_ok=True)
    BENCH.write_text(json.dumps(rec, indent=1))


def cmd_forecast(args: argparse.Namespace) -> None:
    chs = chapters(args.timeline)
    rate = hourly(args.gpu)
    total, missing = 0.0, []
    print(f"{args.gpu} at ${rate:.3f}/h (Modal's published GPU + CPU + memory rates)")
    for crop in ("wide", "tall"):
        s = measured(args.gpu, crop)
        jobs = plan.plan_frames(chs, crops=(crop,))
        if s is None:
            missing.append(crop)
            print(
                f"  {crop}: {len(jobs)} frames, not benchmarked on {args.gpu} (run bench)"
            )
            continue
        usd = plan.forecast_usd(len(jobs), s, rate)
        total += usd
        hours = len(jobs) * s / 3600
        print(
            f"  {crop}: {len(jobs)} frames x {s:.1f} s x ${rate:.3f}/h = ${usd:.2f} ({hours:.1f} GPU-h)"
        )
    if missing:
        print(
            f"no full-film forecast: {', '.join(missing)} not benchmarked on {args.gpu}"
        )
        return
    print(
        f"full film forecast: ${total:.2f}; the film's cap is ${plan.FILM_CAP_USD:.0f} "
        "and the run needs Harrison's approval"
    )


def cmd_stills(args: argparse.Namespace) -> None:
    pairs = plan.parse_pairs(args.pairs, settings.SCENES[args.scene]["crops"])
    upload(scene=args.scene)
    tasks = [
        blend_task(c, f, f"stills/{c}_{f:04d}.png", scene=args.scene, force=args.force)
        for c, f in pairs
    ]
    # The bench measured the hillside only; another scene is priced at its timeout (worst case).
    s = measured(args.gpu) if args.scene == "hillside" else None
    launch(tasks, args.gpu, s, args)
    dest = CACHE / "stills"
    for t in tasks:
        try:
            fetch(t["out8"], dest / Path(t["out8"]).name)
        except (FileNotFoundError, OSError) as exc:  # a failed frame has no file
            print(f"  not downloaded {t['out8']}: {exc}")
    print(f"stills: {dest}")


def cmd_frames(args: argparse.Namespace) -> None:
    crops = ("wide", "tall") if args.crop == "both" else (args.crop,)
    jobs = plan.plan_frames(
        chapters(args.timeline),
        crops=crops,
        only=set(args.chapter) if args.chapter else None,
    )
    todo = plan.pending(jobs, existing("frames"))
    if args.limit is not None:
        todo = todo[: args.limit]
    s = measured(args.gpu)
    if s is None:
        raise SystemExit(
            f"no hillside bench on {args.gpu}: run bench first, so the forecast is measured"
        )
    print(
        f"frames: {len(jobs)} planned, {len(jobs) - len(plan.pending(jobs, existing('frames')))} done, {len(todo)} to render"
    )
    if args.dry_run:
        rate = hourly(args.gpu)
        print(
            f"dry run: forecast ${plan.forecast_usd(len(todo), s, rate):.2f}, spent ${spent():.2f}, cap ${args.cap:.2f}"
        )
        return
    if not args.no_upload:
        upload()
    tasks = [blend_task(j.crop, j.frame, f"frames/{j.key}") for j in todo]
    launch(tasks, args.gpu, s, args, detach=True)


def cmd_download(args: argparse.Namespace) -> None:
    pairs = [("frames", CACHE / "frames"), ("stills", CACHE / "stills")]
    if args.masters:
        pairs += [("frames16", CACHE / "frames16"), ("stills16", CACHE / "stills16")]
    for prefix, dest in pairs:
        entries = listdir(prefix)
        n = 0
        for e in entries:
            if not e.path.endswith(".png"):
                continue
            local = dest / e.path.removeprefix(prefix + "/")
            if local.exists() and local.stat().st_size == e.size:
                continue
            fetch(e.path, local)
            n += 1
        print(f"download: {n} new files into {dest}")


def cmd_spend(args: argparse.Namespace) -> None:
    by_app = billed()
    runs = {r.get("app_id"): r for r in read_ledger()}
    for app_id, usd in sorted(by_app.items()):
        r = runs.get(app_id, {})
        print(
            f"  {app_id}  ${usd:.4f}  {r.get('cmd', '')} {r.get('gpu', '')} {r.get('started', '')}"
        )
    print(
        f"billed (modal billing report since {SPEND_SINCE}, UTC): ${sum(by_app.values()):.4f}"
    )
    print(
        f"spend to date for the gate (billed + unbilled launch forecasts): ${spent():.4f}"
    )


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn, gpu: bool = True) -> argparse.ArgumentParser:
        sp = sub.add_parser(name)
        sp.set_defaults(fn=fn)
        if gpu:
            sp.add_argument(
                "--gpu", default=DEFAULT_GPU, choices=sorted(plan.GPU_RATE_KEYS)
            )
            sp.add_argument(
                "--cap",
                type=float,
                default=plan.DEFAULT_CAP_USD,
                help="USD; default %(default)s",
            )
            sp.add_argument(
                "--allow-over",
                action="store_true",
                help="coordinator only, after Harrison approves",
            )
        return sp

    sp = add("smoke", cmd_smoke)
    sp.add_argument("--scene", default="smoke", choices=["smoke", "proxy"])
    sp.add_argument("--samples", type=int, default=64)
    sp.add_argument("--device", default=settings.DEVICE, choices=["OPTIX", "CUDA"])
    sp = add("bench", cmd_bench)
    sp.add_argument("--scene", default="blend", choices=["blend", "proxy"])
    sp.add_argument("--frame", type=int)
    sp.add_argument("--timeline", type=Path, default=TIMELINE)
    sp = add("forecast", cmd_forecast)
    sp.add_argument("--timeline", type=Path, default=TIMELINE)
    sp = add("stills", cmd_stills)
    sp.add_argument("pairs", nargs="+", help="crop:frame, e.g. wide:120 tall:300")
    sp.add_argument(
        "--scene",
        default="hillside",
        choices=sorted(settings.SCENES),
        help="which .blend: the film (hillside) or a stand-alone still",
    )
    sp.add_argument(
        "--force", action="store_true", help="re-render stills that already exist"
    )
    sp = add("frames", cmd_frames)
    sp.add_argument("--crop", default="both", choices=["both", *settings.CROPS])
    sp.add_argument("--chapter", action="append", help="only this chapter (repeatable)")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-upload", action="store_true")
    sp.add_argument("--timeline", type=Path, default=TIMELINE)
    sp = add("download", cmd_download, gpu=False)
    sp.add_argument("--masters", action="store_true", help="also the 16-bit PNGs")
    add("spend", cmd_spend, gpu=False)
    sp = add("upload", lambda a: upload(force=a.all), gpu=False)
    sp.add_argument("--all", action="store_true")
    args = p.parse_args(argv)
    try:
        args.fn(args)
    except plan.BudgetError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
