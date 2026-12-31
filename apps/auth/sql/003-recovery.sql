CREATE FUNCTION remove_key(uid text, key_id text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtext('auth.recovery'));
 DELETE FROM auth.passkey WHERE id=key_id AND "userId"=uid AND
   EXISTS(SELECT FROM auth.passkey WHERE "userId"=uid AND id<>key_id);
 RETURN FOUND;
END $$;
REVOKE DELETE ON passkey FROM signin_runtime;
GRANT EXECUTE ON FUNCTION remove_key(text,text) TO signin_runtime;

CREATE FUNCTION provider_enabled(pid text, domain_name text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT public.signin_provider(pid,domain_name)
$$;
GRANT EXECUTE ON FUNCTION provider_enabled(text,text) TO signin_runtime;

-- Membership changes can check enrollment without access to credential data.
CREATE FUNCTION mirror_key() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='INSERT' THEN
   INSERT INTO public.signin_recovery VALUES(NEW."userId") ON CONFLICT DO NOTHING;
 ELSE
   DELETE FROM public.signin_recovery WHERE subject=OLD."userId" AND
     NOT EXISTS (SELECT FROM auth.passkey WHERE "userId"=OLD."userId");
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER key_state AFTER INSERT OR DELETE ON passkey
 FOR EACH ROW EXECUTE FUNCTION mirror_key();
REVOKE UPDATE ON passkey FROM signin_runtime;
GRANT UPDATE (counter,name) ON passkey TO signin_runtime;

CREATE OR REPLACE FUNCTION security_info(sid text, org uuid, change text DEFAULT NULL, enabled boolean DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE info jsonb; ready boolean;
BEGIN
 -- Serialize owner enrollment checks with key removal.
 IF change IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtext('auth.recovery')); END IF;
 info:=public.signin_context(sid,org,CASE WHEN change IS NOT NULL THEN 'lock' END);
 IF info IS NULL OR info ? 'denied' THEN RETURN info; END IF;
 IF NOT (info->>'owner')::boolean THEN
   IF change IS NOT NULL THEN RETURN '{"denied":true}'; END IF;
   RETURN info;
 END IF;
 SELECT NOT EXISTS(SELECT FROM public.signin_owners(org) AS o(uid)
   WHERE NOT EXISTS(SELECT FROM auth.passkey k WHERE k."userId"=o.uid)) INTO ready;
 IF change IS NOT NULL THEN
   IF enabled AND NOT ready THEN RETURN '{"conflict":true}'; END IF;
   info:=public.signin_context(sid,org,change,enabled);
 END IF;
 RETURN jsonb_set(info,'{policy,recoveryReady}',to_jsonb(ready));
END $$;
