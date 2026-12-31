"""A cold-start forecast. Return only timings for stages of a visible job."""

from sqlalchemy import Connection

from app.services.build_estimate import BUILDS, LOOKED_AT
from app.services.scan_build import MESH_RECIPE


def install_forecast(c: Connection) -> None:
    # Keep options, counts, file sizes and per-tool telemetry inside the function.
    # Match build_estimate's fallback order, excluding the scan's own track and focus.
    c.exec_driver_sql(f"""
        CREATE FUNCTION public.teloverse_forecast(requested uuid)
        RETURNS TABLE(stage text, seconds double precision, rough boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        WITH scope AS (
            SELECT nullif(current_setting('teloverse.tenant',true),'')::uuid AS tenant,
                   nullif(current_setting('teloverse.place',true),'')::uuid AS pin
        ), target AS (
            SELECT j.* FROM public.jobs j JOIN public.captures c ON c.id=j.capture_id, scope
            WHERE j.id=requested AND c.owner_id=tenant AND (pin IS NULL OR EXISTS (
                SELECT FROM public.scenes s LEFT JOIN public.scene_scans v ON v.scene_id=s.id
                WHERE s.id=pin AND s.owner_id=tenant AND (s.capture_id=c.id OR v.capture_id=c.id
                    OR c.metadata->>'sceneId'=s.id::text OR c.metadata->>'liveScan'=v.id::text)
            ))
        ), candidates AS (
            SELECT -1 AS tier,id,capture_id,params,finished_at FROM target
            UNION ALL
            SELECT levels.tier,h.* FROM target t,generate_series(0,2) AS levels(tier),
            LATERAL (
                SELECT j.id,j.capture_id,j.params,j.finished_at FROM public.jobs j
                WHERE j.status='complete' AND j.finished_at<t.created_at
                    AND j.recipe=CASE WHEN levels.tier=2 THEN '{MESH_RECIPE}' ELSE t.recipe END
                    AND (levels.tier<>0 OR j.recipe_version=t.recipe_version)
                ORDER BY j.finished_at DESC LIMIT {LOOKED_AT}
            ) h
        ), shapes AS (
            SELECT c.*, (
                SELECT jsonb_object_agg(k, v-'track'-'focus') FROM jsonb_each(c.params) p(k,v)
                WHERE jsonb_typeof(v)='object' AND v-'track'-'focus'<>'{{}}'::jsonb
            ) AS shape FROM candidates c
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY tier ORDER BY finished_at DESC) AS n
            FROM shapes WHERE tier<>0 OR shape IS NOT DISTINCT FROM (SELECT shape FROM shapes WHERE tier=-1)
        ), sized AS (
            SELECT r.*,
                (SELECT sum(bytes)::float8 FROM public.capture_files WHERE capture_id=r.capture_id) AS size,
                (SELECT (metrics->>'frames')::float8 FROM public.job_steps
                 WHERE job_id=r.id AND metrics->>'frames' ~ '^[1-9][0-9]*$'
                 ORDER BY ordinal LIMIT 1) AS photos,
                (SELECT array_agg(stage_id ORDER BY stage_id) FROM public.job_steps WHERE job_id=r.id) AS stages
            FROM ranked r WHERE n<={BUILDS}
        ), paired AS (
            SELECT h.tier, step.stage_id, extract(epoch FROM step.finished_at-step.started_at) AS elapsed,
                least(5,greatest(0.2,coalesce(
                    CASE WHEN step.stage_id<>'normalize' THEN t.photos/h.photos END,
                    t.size/nullif(h.size,0),1))) AS ratio
            FROM sized h JOIN public.job_steps step ON step.job_id=h.id, sized t
            WHERE t.tier=-1 AND h.tier>=0 AND step.stage_id=ANY(t.stages)
              AND step.started_at IS NOT NULL AND step.finished_at IS NOT NULL
              AND NOT (step.metrics ? 'startedFrom')
              AND NOT EXISTS (SELECT FROM sized prior WHERE prior.tier=h.tier AND prior.n<h.n
                              AND prior.stages IS DISTINCT FROM h.stages)
        )
        SELECT stage_id::text, percentile_cont(0.5) WITHIN GROUP (
            ORDER BY elapsed * CASE WHEN stage_id='pose' THEN ratio ELSE (1+ratio)/2 END
        ), tier>0 FROM paired WHERE tier=(SELECT min(tier) FROM paired) GROUP BY tier,stage_id
        $$;
        REVOKE ALL ON FUNCTION public.teloverse_forecast(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.teloverse_forecast(uuid) TO teloverse_tenant;
    """)  # noqa: S608 - only static recipe and sample limits
