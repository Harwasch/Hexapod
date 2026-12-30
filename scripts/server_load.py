"""How busy the API's machine was, minute by minute, from Fly's own metrics. Read-only.

Prints numbers only: the Actions log is public. Busy and steal are percent of one core;
balance is the CPU credit left and throttle the time it was held back, as Fly reports them.

Run: FLY_API_TOKEN=... python3 scripts/server_load.py twin-api 12
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

QUERIES = {
    "busy": 'sum by (instance)(rate(fly_instance_cpu{{app="{app}",mode!~"idle|iowait|steal"}}[5m]))',
    "steal": 'sum by (instance)(rate(fly_instance_cpu{{app="{app}",mode="steal"}}[5m]))',
    "baseline": 'max by (instance)(fly_instance_cpu_baseline{{app="{app}"}})',
    "balance": 'max by (instance)(fly_instance_cpu_balance{{app="{app}"}})',
    "throttle": 'sum by (instance)(rate(fly_instance_cpu_throttle{{app="{app}"}}[5m]))',
    "load5": 'max by (instance)(fly_instance_load_average{{app="{app}",minutes="5"}})',
    "answers/min": '60*sum(rate(fly_app_http_responses_count{{app="{app}"}}[5m]))',
    "p50 s": "histogram_quantile(0.5,sum by (le)"
    '(rate(fly_app_http_response_time_seconds_bucket{{app="{app}"}}[5m])))',
    "p95 s": "histogram_quantile(0.95,sum by (le)"
    '(rate(fly_app_http_response_time_seconds_bucket{{app="{app}"}}[5m])))',
}


def ask(query: str, start: float, end: float, step: int) -> list[dict[str, Any]]:
    org = os.environ.get("FLY_ORG") or "personal"
    data = {"query": query, "start": start, "end": end, "step": step}
    token = os.environ["FLY_API_TOKEN"]
    request = urllib.request.Request(
        f"https://api.fly.io/prometheus/{org}/api/v1/query_range?" + urllib.parse.urlencode(data),
        headers={"Authorization": token if token.startswith("FlyV1") else f"Bearer {token}"},
    )
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)["data"]["result"]


def main(app: str, hours: float) -> None:
    end, step = time.time(), 600
    machines: dict[str, int] = {}
    for name, query in QUERIES.items():
        try:
            series = ask(query.format(app=app), end - hours * 3600, end, step)
        except urllib.error.HTTPError as error:
            print(f"{name}: HTTP {error.code}")
            continue
        print(f"== {name}: {len(series)} series")
        for row in series:
            who = row["metric"].get("instance", "all")
            number = machines.setdefault(who, len(machines) + 1) if who != "all" else 0
            points = (
                f"{datetime.fromtimestamp(at, UTC):%H:%M}={float(value):.3g}"
                for at, value in row["values"]
            )
            print(f"machine {number or 'all'}:", " ".join(points))


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]))
