-- A source owns a directory entry only. Never grant the plugin profile ownership.
CREATE FUNCTION preserve_profile() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW."profileSourceId":=NULL;
 RETURN NEW;
END $$;
UPDATE "scimSubject" SET "profileSourceId"=NULL;
CREATE TRIGGER personal_profile BEFORE INSERT OR UPDATE OF "profileSourceId" ON "scimSubject"
 FOR EACH ROW EXECUTE FUNCTION preserve_profile();

CREATE FUNCTION directory_scope(connection text,uid text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
 SELECT public.signin_directory_scope(connection,uid)
$$;
GRANT EXECUTE ON FUNCTION directory_scope(text,text) TO signin_runtime;

-- Only a user created in the directory transaction is eligible for first login.
CREATE TABLE pending_company (
 uid text PRIMARY KEY REFERENCES "user" ON DELETE CASCADE,
 source text UNIQUE NOT NULL REFERENCES "scimUser" ON DELETE CASCADE
);
CREATE FUNCTION bind_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE scope jsonb; address text; verified boolean; created_here boolean;
BEGIN
 scope:=public.signin_directory_scope(NEW."connectionId",NEW."userId");
 IF TG_OP='UPDATE' AND NOT NEW.active THEN RETURN NEW; END IF;
 SELECT email,"emailVerified",xmin=pg_current_xact_id()::xid INTO STRICT address,verified,created_here
   FROM auth."user" WHERE id=NEW."userId" FOR UPDATE;
 IF scope->>'domain' IS NULL OR lower(NEW."primaryEmail")<>address OR lower(NEW."userName")<>address
    OR split_part(address,'@',2)<>lower(scope->>'domain')
    OR EXISTS(SELECT FROM jsonb_array_elements(NEW."serializedEmails"::jsonb) AS e
              WHERE lower(split_part(e->>'value','@',2)) IS DISTINCT FROM lower(scope->>'domain'))
    OR NOT public.signin_directory(NEW."connectionId") THEN
    RAISE EXCEPTION 'Invalid directory profile';
 END IF;
 IF TG_OP='INSERT' THEN
   IF created_here THEN
     INSERT INTO auth.pending_company VALUES(NEW."userId",NEW.id);
   ELSIF NOT (verified AND (scope->>'member')::boolean) THEN
     RAISE EXCEPTION 'Membership required';
   END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER source_binding AFTER INSERT OR UPDATE ON "scimUser"
 FOR EACH ROW EXECUTE FUNCTION bind_directory();

CREATE FUNCTION first_company(address text,pid text) RETURNS text
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT p.uid FROM auth.pending_company p JOIN auth."user" u ON u.id=p.uid
 JOIN auth."scimUser" d ON d.id=p.source AND d."userId"=p.uid
 WHERE d.active AND u.email=lower(address) AND NOT u."emailVerified"
   AND lower(d."primaryEmail")=u.email AND NOT coalesce(u."twoFactorEnabled",false)
   AND public.signin_directory_scope(d."connectionId",p.uid)->>'provider'=pid
   AND public.signin_directory(d."connectionId")
   AND NOT EXISTS(SELECT FROM auth.account WHERE "userId"=p.uid)
   AND NOT EXISTS(SELECT FROM auth.passkey WHERE "userId"=p.uid)
   AND NOT EXISTS(SELECT FROM auth."session" WHERE "userId"=p.uid)
$$;
GRANT EXECUTE ON FUNCTION first_company(text,text) TO signin_runtime;

-- Serialize company sessions with directory removal. Other methods remain independent.
CREATE OR REPLACE FUNCTION check_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
 DELETE FROM auth.pending_company WHERE uid=NEW."userId";
 IF EXISTS (SELECT FROM auth."scimUser" d WHERE d."userId"=NEW."userId" AND NOT d.active
     AND split_part(NEW.method,'sso:',2)=public.signin_directory_scope(d."connectionId",d."userId")->>'provider')
 THEN RAISE EXCEPTION 'Inactive company membership'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION directory_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE pid text;
BEGIN
 IF TG_OP='UPDATE' AND (NOT OLD.active OR NEW.active) THEN RETURN NULL; END IF;
 IF TG_OP='DELETE' AND NOT OLD.active THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT FROM auth."user" WHERE id=OLD."userId") THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(OLD."userId",1));
 pid:=public.signin_directory_scope(OLD."connectionId",OLD."userId")->>'provider';
 PERFORM public.signin_remove(OLD."connectionId",OLD."userId");
 DELETE FROM auth.pending_company WHERE uid=OLD."userId";
 DELETE FROM auth."session" WHERE "userId"=OLD."userId" AND split_part(method,'sso:',2)=pid;
 RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION security_info(sid text, org uuid, change text DEFAULT NULL, enabled boolean DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE info jsonb; ready boolean;
BEGIN
 IF change IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtext('auth.recovery')); END IF;
 info:=public.signin_context(sid,org,CASE WHEN change IS NOT NULL THEN 'lock' END);
 IF info IS NULL OR info ? 'denied' THEN RETURN info; END IF;
 IF NOT (info->>'owner')::boolean THEN
   IF change IS NOT NULL THEN RETURN '{"denied":true}'; END IF;
   RETURN info;
 END IF;
 SELECT NOT EXISTS(SELECT FROM public.signin_owners(org) AS o(uid)
   WHERE NOT EXISTS(SELECT FROM public.signin_recovery r WHERE r.subject=o.uid)) INTO ready;
 IF change IS NOT NULL THEN
   IF enabled AND NOT ready THEN RETURN '{"conflict":true}'; END IF;
   info:=public.signin_context(sid,org,change,enabled);
 END IF;
 IF info ? 'provider' THEN
   info:=jsonb_set(info,'{policy,unlinkedMembers}',(SELECT to_jsonb(count(*)) FROM public.signin_members(org) AS m(uid)
     WHERE NOT EXISTS(SELECT FROM auth.account a WHERE a."userId"=m.uid AND a."providerId"=info->>'provider')));
 END IF;
 RETURN jsonb_set(info,'{policy,recoveryReady}',to_jsonb(ready));
END $$;
