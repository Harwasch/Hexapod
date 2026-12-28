"""Modal entry point for route ours. The Function is the only credentialed image."""

import os
from pathlib import Path
from uuid import UUID

import httpx2
import modal
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from runner.api import API_WINDOW, RunAPI
from runner.loop import run
from runner.money import LIMIT
from runner.sandbox import create, host, with_kit

app = modal.App("agent-cloud")
image = with_kit(
    modal.Image.debian_slim(python_version="3.12").pip_install(
        "anthropic==1.6.0", "openai==3.76.1", "httpx2==2.18.4", "modal==1.7.1"
    ),
    Path(__file__).resolve().parent.parent / "agent-kit",
).add_local_python_source("runner")


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("agent-runner"), modal.Secret.from_name("agent-models")],
    # Leave time for claim and cleanup retries outside the 90-minute work deadline.
    timeout=LIMIT + 3 * API_WINDOW + 120,
    retries=0,
    single_use_containers=True,
)
async def run_ours(scene_id: str | UUID, run_id: str | UUID) -> str | None:
    url = os.environ["WORLDOPS_URL"]
    storage = os.environ["OBJECT_STORAGE_ENDPOINT_URL"]
    async with (
        httpx2.AsyncClient(base_url=f"https://{host(url)}", timeout=15, trust_env=False) as http,
        AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"], max_retries=0) as claude,
        AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"], max_retries=0) as openai,
    ):
        api = RunAPI(http, UUID(str(scene_id)), UUID(str(run_id)), os.environ["AGENT_RUNNER_KEY"])
        return await run(api, lambda key: create(app, url, storage, key), claude, openai)
