"""Scan builds on Modal: one CPU container per queued job, many at once.

Until this module, every build went through one Fly machine (`python -m app.worker`,
shared-cpu-2x, 2 GB, a 20 GB volume): a second scan waited for the first, and the CPU
stages of a build -- pulling 350 frames out of a 4K video, packing the result -- ran on two
shared cores. Here the same worker code runs in a Modal container instead:

* **One container per job.** The API spawns `run_build` when it queues a job
  (app/services/build_dispatch.py). The container runs the unchanged `Worker` loop with
  one slot: it claims the oldest claimable job (`claim_next`'s `SKIP LOCKED`, so two
  containers never take the same row), supervises it to a terminal status, claims again
  while the queue has work, and exits after `WORKER_IDLE_EXIT_S` of nothing. Ten jobs
  queued at once start ten containers, each claiming one; a spawn that finds the queue
  empty exits within a minute, which is the price of never needing a count.
* **CPU stages here, GPU stages where they always went.** Stages without `gpu:` run in
  this container (LocalRunner) on `CPU` real cores next to R2; stages with `gpu:` are
  dispatched from here to `twin-pipeline`'s `run_stage_<tier>` exactly as the Fly worker
  dispatched them (`WORKER_RUNNER=cloud`, `WORKER_CLOUD_PROVIDERS=modal`). Inside a Modal
  container the client is already authenticated to the workspace, so no Modal token is
  stored anywhere for this hop.
* **Leases still decide ownership.** A container that dies (out of memory, Modal host
  loss, a deploy) stops heartbeating; after `WORKER_LEASE_S` its job is claimable again.
  `retries` restarts the call, the next container reclaims the job and resumes from the
  stages already recorded, and the reaper (`app/worker/reaper.py`) still cancels remote
  calls of runs that are over.
* **A ceiling, not a queue of our own.** `MAX_BUILDS` caps how many run at once; spawns
  past it wait in Modal's own queue, and each running container claims again before it
  exits, so nothing queued is left behind when the cap is hit.

Deploy (operator, from the repo root, with the `twin-builds-env` secret created first --
docs/DEPLOYMENT.md, "Builds on Modal"):

    modal deploy infra/modal/builds.py

Nothing calls this until the API runs with `BUILD_RUNNER=modal`. With the default
(`fly`) the Fly worker keeps every job, so deploying this changes nothing by itself.
"""

from __future__ import annotations

import os
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent

#: The name the API spawns under (Settings.build_modal_app). A test copy deploys under its
#: own name and secret, e.g. `BUILD_MODAL_APP=twin-builds-test
#: BUILD_MODAL_SECRET=twin-builds-test-env modal deploy --env staging infra/modal/builds.py`,
#: so a test build never reads production's database or bucket.
APP_NAME = os.environ.get("BUILD_MODAL_APP", "twin-builds")
SECRET_NAME = os.environ.get("BUILD_MODAL_SECRET", "twin-builds-env")
#: Real cores and memory of one build container. Frame extraction decodes 4K HEVC and the
#: packing stages are numpy over whole scans: 8 cores and 32 GB is ~4x the Fly worker's
#: shared cores at $0.047/core-hour (modal.com/pricing, read 2026-12-27), about $0.38/h.
CPU = 8.0
MEMORY_MIB = 32 * 1024
#: Scratch for one job's workdir: a 4-minute scan is ~2.1 GB of archive, its unpacked
#: copy and 350 frames. The Fly volume was 20 GB for one job and its leftovers.
EPHEMERAL_DISK_MIB = 100 * 1024
#: Modal's maximum. A build's own deadline (`WORKER_DEADLINE_FACTOR` x the estimate) and
#: its cost cap stop it long before this; this only bounds a container whose supervisor
#: hangs. Never shorter than 2x the longest forecast run (owner rule, 2026-11-06).
TIMEOUT_S = 24 * 60 * 60
#: Builds at once. A spawn past this waits for a container to free up.
MAX_BUILDS = int(os.environ.get("BUILD_MAX_CONCURRENT", "10"))
#: A crashed container's call is retried; its job is reclaimed once its lease lapses.
RETRIES = modal.Retries(max_retries=3, initial_delay=30.0, backoff_coefficient=2.0)

#: What the Fly worker's `[env]` set (fly.toml), less what a container does differently.
WORKER_ENV = {
    "APP_ENV": "production",
    "OBJECT_STORAGE_REGION": "auto",
    "WORKER_RUNNER": "cloud",
    "WORKER_CLOUD_PROVIDERS": "modal",
    "WORKER_WORKDIR": "/work/worker",
    # One job per container: concurrency comes from containers, not slots.
    "WORKER_CONCURRENCY": "1",
    "WORKER_CPU_ONLY_SLOTS": "0",
    # Claim again for this long after a job ends, then let the container go. Long enough
    # to pick up a job queued behind the cap, short enough that an idle one costs cents.
    "WORKER_IDLE_EXIT_S": "45",
    "WORKER_IDLE_MAX_S": "4",
    # The container's own scratch disk, so the guard's floor scales with it.
    "WORKER_MIN_FREE_GB": "10",
    "PYTHONUNBUFFERED": "1",
    "QT_QPA_PLATFORM": "offscreen",
}

# The API image already holds the worker, the pipeline, COLMAP and the Modal client, and
# is what the Fly worker ran, so a build here runs the same bytes. Modal runs it as root
# (the image ends `USER api`, which Modal's own entrypoint does not need).
# Only the deploying machine has the repository: a container imports this file as
# /root/builds.py, where REPO_ROOT is `/` (the crash infra/modal/app.py's CI step guards
# against), and needs no image definition of its own.
if modal.is_local():
    image = (
        modal.Image.from_dockerfile(
            REPO_ROOT / "infra/api.Dockerfile",
            context_dir=REPO_ROOT,
            # The file `docker build` and Fly use, so no .env, .git or local venv ships.
            ignore=modal.FilePatternMatcher.from_file(REPO_ROOT / ".dockerignore"),
        )
        .dockerfile_commands(["USER root"])
        .env(WORKER_ENV)
    )
else:
    image = modal.Image.debian_slim()

app = modal.App(APP_NAME)


@app.function(
    image=image,
    cpu=CPU,
    memory=MEMORY_MIB,
    ephemeral_disk=EPHEMERAL_DISK_MIB,
    timeout=TIMEOUT_S,
    retries=RETRIES,
    max_containers=MAX_BUILDS,
    # DATABASE_URL, OBJECT_STORAGE_* and the publish bucket, QUEUE_CHECK_URL and
    # WORKER_HEARTBEAT_URL: the Fly worker's secrets, nothing more (docs/DEPLOYMENT.md).
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    # Never reuse a container across calls: one job's workdir never meets another's.
    single_use_containers=True,
)
def run_build(reason: str = "enqueue") -> dict[str, object]:
    """Run the worker loop until the queue is empty: normally one job, sometimes more."""
    import logging
    import sys

    os.chdir("/app")
    sys.path.insert(0, "/app")
    logging.basicConfig(level="INFO", stream=sys.stderr)
    from app.worker.loop import Worker

    worker = Worker.from_settings()
    log = logging.getLogger("app.worker")
    log.info("build container %s: started for %s", worker.worker_id, reason)
    if reason == "reap":
        # A cancel: cancel any remote call the job left running, then look for work.
        worker.reap_abandoned()
    ran = worker.run_forever()
    log.info("build container %s: ran %d job(s)", worker.worker_id, ran)
    return {"worker": worker.worker_id, "jobs": ran, "reason": reason}
