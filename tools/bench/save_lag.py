"""Mesh piece save lag and time to first mesh, read from a live sim run's database.

Run with apps/api/.venv/bin/python (psycopg):  save_lag.py <database name> <pg port> <out.json>

Save lag per mesh piece: the row's `created_at` (when the API committed it) minus the piece's
`received_ms` (when the photo worker got the phone's packet) and minus its `device_ms` (when the
phone captured it). Production showed a 38 s median between capture and save. First mesh: the
first committed mesh piece minus the scene's first phone capture (`device_ms`, any layer).
Needs the scenes kept after the room stops (LIVE_DEV_KEEP=1).
"""

import json
import sys
from pathlib import Path

import psycopg

SQL = """
WITH e AS (
  SELECT scene_id, data->>'layer' AS layer,
         extract(epoch FROM created_at) * 1000 AS saved,
         (data->>'received_ms')::float8 AS received,
         (data->>'device_ms')::float8 AS device
  FROM scene_elements
)
SELECT scene_id::text,
       count(*) FILTER (WHERE layer = 'mesh'),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY saved - received) FILTER (WHERE layer = 'mesh'),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY saved - received) FILTER (WHERE layer = 'mesh'),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY saved - device) FILTER (WHERE layer = 'mesh'),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY saved - device) FILTER (WHERE layer = 'mesh'),
       min(saved) FILTER (WHERE layer = 'mesh') - min(device)
FROM e GROUP BY 1 ORDER BY min(saved)
"""


def main() -> None:
    db, port, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    with psycopg.connect(f"postgresql://postgres@127.0.0.1:{port}/{db}") as conn:
        rows = conn.execute(SQL).fetchall()
    keys = ["scene", "pieces", "p50", "p95", "captureP50", "captureP95", "firstMeshMs"]
    scenes = [
        {
            k: (round(v) if isinstance(v, float) else v)
            for k, v in zip(keys, r, strict=True)
        }
        for r in rows
    ]
    out.write_text(json.dumps(scenes, indent=2) + "\n")
    print(json.dumps(scenes))


if __name__ == "__main__":
    main()
