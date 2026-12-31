"""Only fixed numeric projections cross the handler's transaction-local scope."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session


def scoped(db: Session) -> bool:
    return isinstance(db.info.get("tenant_scope"), tuple)


def total(
    db: Session,
    metric: str,
    *,
    who: UUID | None = None,
    bucket: str | None = None,
    now: datetime | None = None,
) -> int:
    return int(number(db, metric, who=who, bucket=bucket, now=now) or 0)


def number(
    db: Session,
    metric: str,
    *,
    who: UUID | None = None,
    bucket: str | None = None,
    now: datetime | None = None,
) -> Decimal | None:
    # Keep the caller's locks and snapshot. Never open a second connection here.
    result: Decimal | None = db.scalar(
        select(func.public.teloverse_total(metric, now or func.statement_timestamp(), who, bucket))
    )
    return result


def install_totals(c: Connection) -> None:
    c.exec_driver_sql("""
        CREATE FUNCTION public.teloverse_total(metric text, observed timestamptz, subject uuid, bucket text)
        RETURNS numeric LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path=pg_catalog,pg_temp SET timezone='UTC' AS $$
        DECLARE since timestamptz := observed - interval '24 hours';
        BEGIN
          CASE metric
          WHEN 'available' THEN RETURN (
            SELECT count(*) FROM public.accounts
             WHERE id=subject AND id=nullif(current_setting('teloverse.tenant',true),'')::uuid
               AND suspended_at IS NULL AND deleted_at IS NULL);
          WHEN 'agent' THEN RETURN (
            SELECT sum(coalesce(actual_microusd,reserved_microusd)) FROM public.agent_charges WHERE at>=since);
          WHEN 'draw' THEN RETURN (
            SELECT sum(CASE
              WHEN status='queued' AND observed>=least(deadline,created_at+interval '120 seconds') THEN 0
              WHEN status='collecting' AND observed>=least(deadline,created_at+interval '5 minutes') THEN 0
              ELSE coalesce(cost_micros,reserved_micros) END)
            FROM public.draw_views WHERE created_at>=date_trunc('day',observed) AND request->>'model'=bucket);
          WHEN 'average' THEN RETURN (
            SELECT avg(cost_micros) FROM public.draw_views
            WHERE created_at>=date_trunc('day',observed) AND request->>'model'=bucket AND status='done');
          WHEN 'alerts' THEN RETURN (SELECT micros FROM public.alert_spend WHERE day=observed::date);
          WHEN 'requests' THEN RETURN (
            SELECT count(*) FROM public.scan_requests WHERE created_at>now()-interval '1 day');
          WHEN 'live' THEN RETURN (SELECT count(*) FROM public.jobs WHERE recipe='live-mesh' AND created_at>=since);
          WHEN 'phone' THEN RETURN (
            SELECT count(*) FROM public.captures WHERE metadata->>'origin'='phone-key' AND created_at>=since);
          WHEN 'rooms' THEN RETURN (
            SELECT count(*) FROM public.scene_scans v JOIN public.scenes s ON s.id=v.scene_id
            WHERE s.phone_owned AND v.capture_id IS NULL AND v.started_at>=since AND NOT v.joined);
          WHEN 'signups' THEN RETURN (
            SELECT count(*) FROM public.accounts WHERE created_at>since AND (bucket IS NULL OR kind=bucket));
          WHEN 'personal' THEN RETURN (
            SELECT (bucket::jsonb->>public.signin_plan(a))::bigint FROM public.accounts a
            JOIN public.people p ON p.principal_id=a.principal_id
            JOIN public.memberships m ON m.person_id=p.id
            WHERE p.id=subject AND m.account_id=nullif(current_setting('teloverse.tenant',true),'')::uuid);
          WHEN 'owned' THEN RETURN (
            SELECT count(*) FROM public.memberships m JOIN public.accounts a ON m.account_id=a.id
            JOIN public.people p ON p.id=m.person_id
            WHERE m.person_id=subject AND m.role='owner' AND a.principal_id IS DISTINCT FROM p.principal_id);
          WHEN 'build' THEN RETURN (
            SELECT count(*) FROM public.usage_events WHERE person_id=subject AND kind='build' AND at>since);
          WHEN 'guest' THEN RETURN (
            SELECT count(*) FROM public.usage_events WHERE owner_id=subject AND kind='scan' AND at>since);
          WHEN 'place_limit' THEN RETURN (
            SELECT (bucket::jsonb->>public.signin_plan(a))::bigint FROM public.accounts a
            WHERE id=nullif(current_setting('teloverse.tenant',true),'')::uuid
            FOR UPDATE);
          WHEN 'places' THEN RETURN (
            SELECT count(*) FROM public.scenes WHERE owner_id=subject AND deleted_at IS NULL);
          WHEN 'sender' THEN RETURN (
            SELECT count(*) FROM public.invite_deliveries WHERE sender_id=subject AND sent_at>since);
          WHEN 'address' THEN RETURN (
            SELECT count(*) FROM public.invite_deliveries WHERE address_hash=bucket AND sent_at>since);
          ELSE RAISE EXCEPTION 'Unknown total';
          END CASE;
        END $$;
        REVOKE ALL ON FUNCTION public.teloverse_total(text,timestamptz,uuid,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.teloverse_total(text,timestamptz,uuid,text) TO teloverse_tenant;
    """)
