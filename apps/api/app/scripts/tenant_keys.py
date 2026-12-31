"""Narrow key operations for a place pin. Key rows stay private."""

from sqlalchemy import Connection

from app.models.account import GUEST_ACCOUNT_ID
from app.services.place_keys import MAX_LIVE_PER_PLACE


def install_keys(c: Connection) -> None:
    c.exec_driver_sql("""
        CREATE FUNCTION public.teloverse_run_key(requested uuid, retire boolean)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF requested IS DISTINCT FROM nullif(current_setting('teloverse.run_key',true),'')::uuid
              THEN RETURN false; END IF;
            IF retire THEN
                UPDATE public.place_keys SET revoked_at=clock_timestamp() WHERE id=requested
                  AND owner_id=nullif(current_setting('teloverse.tenant',true),'')::uuid
                  AND scene_id=nullif(current_setting('teloverse.place',true),'')::uuid
                  AND revoked_at IS NULL AND expires_at>clock_timestamp();
            ELSE
                -- A proposal locks its scene after validation. Do not lock the key first.
                PERFORM FROM public.place_keys WHERE id=requested
                  AND owner_id=nullif(current_setting('teloverse.tenant',true),'')::uuid
                  AND scene_id=nullif(current_setting('teloverse.place',true),'')::uuid
                  AND revoked_at IS NULL AND expires_at>clock_timestamp();
            END IF;
            RETURN FOUND;
        END $$;
        REVOKE ALL ON FUNCTION public.teloverse_run_key(uuid,boolean) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.teloverse_run_key(uuid,boolean) TO teloverse_tenant;
    """)
    # The caller already locked the scene. As in place_keys.issue, lock the
    # organization before revalidating the parent, then inherit its issuer.
    c.exec_driver_sql(f"""
        CREATE FUNCTION public.teloverse_camera(child uuid, digest text)
        RETURNS TABLE(reason text, expiry timestamptz)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            tenant uuid := nullif(current_setting('teloverse.tenant',true),'')::uuid;
            pin uuid := nullif(current_setting('teloverse.place',true),'')::uuid;
            source uuid := nullif(current_setting('teloverse.camera',true),'')::uuid;
            parent record;
            can_view boolean;
            issued timestamptz;
        BEGIN
            reason := 'Key unavailable.';
            SELECT version=0 OR tenant='{GUEST_ACCOUNT_ID}'::uuid INTO can_view
            FROM public.scenes WHERE id=pin AND owner_id=tenant AND deleted_at IS NULL FOR UPDATE;
            IF NOT FOUND THEN RETURN NEXT; RETURN; END IF;
            PERFORM FROM public.accounts WHERE id=tenant AND deleted_at IS NULL AND suspended_at IS NULL
              FOR UPDATE;
            IF NOT FOUND THEN reason := 'Organization unavailable.'; RETURN NEXT; RETURN; END IF;
            IF can_view AND EXISTS (SELECT FROM public.accounts WHERE id=tenant
                                     AND settings->'linksAllowed'='false'::jsonb)
              THEN reason := 'Links disabled.'; RETURN NEXT; RETURN; END IF;
            SELECT expires_at,issued_by,service_issued INTO parent FROM public.place_keys
              WHERE id=source AND owner_id=tenant AND scene_id=pin
              AND revoked_at IS NULL AND 'camera:link'=ANY(scopes) FOR UPDATE;
            issued := clock_timestamp();
            IF NOT FOUND OR parent.expires_at<=issued THEN RETURN NEXT; RETURN; END IF;
            IF parent.issued_by IS NULL AND NOT parent.service_issued AND tenant<>'{GUEST_ACCOUNT_ID}'::uuid
              THEN RETURN NEXT; RETURN; END IF;
            IF parent.issued_by IS NOT NULL AND NOT EXISTS (
                SELECT FROM public.memberships m JOIN public.people p ON p.id=m.person_id
                WHERE m.account_id=tenant AND m.person_id=parent.issued_by
                  AND p.deleted_at IS NULL AND m.role IN ('owner','admin','editor')
            ) THEN reason := 'Insufficient role.'; RETURN NEXT; RETURN; END IF;
            IF (SELECT count(*) FROM public.place_keys WHERE scene_id=pin AND revoked_at IS NULL
                AND expires_at>issued)>={MAX_LIVE_PER_PLACE}
              THEN reason := 'full'; RETURN NEXT; RETURN; END IF;
            expiry := issued + interval '2 hours';
            INSERT INTO public.place_keys
                (id,owner_id,scene_id,key_hash,issued_by,service_issued,label,scopes,created_at,expires_at)
            VALUES(child,tenant,pin,digest,parent.issued_by,parent.service_issued,'Browser camera',
                CASE WHEN can_view THEN ARRAY['place:view','sensor:publish']
                     ELSE ARRAY['sensor:publish'] END,issued,expiry);
            reason := NULL;
            RETURN NEXT;
        END $$;
        REVOKE ALL ON FUNCTION public.teloverse_camera(uuid,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.teloverse_camera(uuid,text) TO teloverse_tenant;
    """)  # noqa: S608 - static guest account and cap
