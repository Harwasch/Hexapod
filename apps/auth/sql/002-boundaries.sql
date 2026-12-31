-- Never copy cookie tokens to the application database.
ALTER TABLE "session" ADD "loginAt" timestamptz NOT NULL, ADD method text NOT NULL;
CREATE UNIQUE INDEX account_subject ON account("providerId","accountId");
CREATE UNIQUE INDEX credential_id ON passkey("credentialID");
CREATE TABLE budget (bucket text PRIMARY KEY, starts timestamptz NOT NULL, hits int NOT NULL);
CREATE TABLE imported (subject text PRIMARY KEY, snapshot text NOT NULL, old_link boolean NOT NULL);

ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
CREATE FUNCTION mirror_session() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' THEN
    DELETE FROM public.signin_sessions WHERE sid=OLD.id;
 ELSIF TG_OP='INSERT' THEN
    INSERT INTO public.signin_sessions VALUES(NEW.id,NEW."userId",NEW."loginAt",NEW."expiresAt",NEW.method);
 ELSE
    IF (NEW.id,NEW."userId",NEW."loginAt",NEW.method) IS DISTINCT FROM
       (OLD.id,OLD."userId",OLD."loginAt",OLD.method) THEN RAISE EXCEPTION 'Immutable login'; END IF;
    UPDATE public.signin_sessions SET expires_at=NEW."expiresAt" WHERE sid=NEW.id;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER session_state AFTER INSERT OR UPDATE OR DELETE ON "session"
 FOR EACH ROW EXECUTE FUNCTION mirror_session();

CREATE FUNCTION directory_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NOT OLD.active OR NEW.active) THEN RETURN NULL; END IF;
 IF TG_OP='DELETE' AND NOT OLD.active THEN RETURN NULL; END IF;
 PERFORM public.signin_remove(OLD."connectionId",OLD."userId");
 DELETE FROM auth."session" WHERE "userId"=OLD."userId";
 RETURN NULL;
END $$;
CREATE TRIGGER directory_removed AFTER UPDATE OF active OR DELETE ON "scimUser"
 FOR EACH ROW EXECUTE FUNCTION directory_change();

CREATE FUNCTION directory_enabled(connection text) RETURNS boolean
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT public.signin_directory(connection)
$$;
CREATE FUNCTION fresh(action text,sid text) RETURNS boolean
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT public.signin_fresh(action,sid)
$$;
CREATE FUNCTION security_info(sid text, org uuid, change text DEFAULT NULL, enabled boolean DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE info jsonb; ready boolean;
BEGIN
 -- Serialize owner enrollment checks with key removal.
 IF change IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtext('auth.recovery')); END IF;
 info:=public.signin_context(sid,org);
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

-- App callers supply person ids only. The privileged lookup lives in public.
CREATE FUNCTION end_sessions(person uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE n integer;
BEGIN
 DELETE FROM auth."session" WHERE "userId"=public.signin_subject(person,false);
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;
CREATE FUNCTION erase_user(person uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE n integer; uid text;
BEGIN
 uid:=public.signin_subject(person,true);
 DELETE FROM auth.imported WHERE subject=uid;
 DELETE FROM auth."user" WHERE id=uid;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;

GRANT USAGE ON SCHEMA auth TO signin_runtime,app_runtime;
GRANT EXECUTE ON FUNCTION end_sessions(uuid),erase_user(uuid) TO app_runtime;
GRANT EXECUTE ON FUNCTION security_info(text,uuid,text,boolean),fresh(text,text),
 directory_enabled(text) TO signin_runtime;
GRANT SELECT,INSERT,UPDATE,DELETE ON "session",verification,"twoFactor",passkey,account,
 "scimUser","scimSubject","scimGroup","scimGroupMember","scimProjectionGrant",
 "scimIdentityTombstone","scimConnectionBinding",budget TO signin_runtime;
GRANT SELECT,INSERT,UPDATE ON "user" TO signin_runtime;
GRANT SELECT,INSERT ON jwks TO signin_runtime;
GRANT SELECT ON "ssoProvider" TO signin_runtime;
