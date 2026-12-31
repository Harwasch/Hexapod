-- Require a completed challenge with user verification before counting the key
-- for recovery. The pinned passkey plugin updates the counter on authentication,
-- including for authenticators whose counter stays at zero.
ALTER TABLE passkey ADD COLUMN tested boolean NOT NULL DEFAULT false;
REVOKE INSERT ON passkey FROM signin_runtime;
GRANT INSERT(id,name,"publicKey","userId","credentialID",counter,"deviceType","backedUp",
             transports,"createdAt",aaguid) ON passkey TO signin_runtime;
DROP TRIGGER key_state ON passkey;
DELETE FROM public.signin_recovery;
CREATE OR REPLACE FUNCTION mirror_key() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
   NEW.tested:=true;
   INSERT INTO public.signin_recovery VALUES(NEW."userId") ON CONFLICT DO NOTHING;
   RETURN NEW;
 END IF;
 DELETE FROM public.signin_recovery WHERE subject=OLD."userId" AND
    NOT EXISTS (SELECT FROM auth.passkey WHERE "userId"=OLD."userId" AND tested AND id<>OLD.id);
 RETURN OLD;
END $$;
CREATE TRIGGER key_state BEFORE UPDATE OF counter OR DELETE ON passkey
 FOR EACH ROW EXECUTE FUNCTION mirror_key();

CREATE OR REPLACE FUNCTION remove_key(uid text, key_id text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtext('auth.recovery'));
 DELETE FROM auth.passkey k WHERE id=key_id AND "userId"=uid AND
   EXISTS(SELECT FROM auth.passkey other WHERE other."userId"=uid AND other.id<>key_id
          AND (NOT k.tested OR other.tested));
 RETURN FOUND;
END $$;

-- Use the same tested-key ledger for enforcing policy and promoting Owners.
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
 RETURN jsonb_set(info,'{policy,recoveryReady}',to_jsonb(ready));
END $$;

-- Serialize login with directory removal. The removal either sees the new
-- session and ends it or the pending login sees the inactive source.
CREATE FUNCTION check_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
 IF NEW.method<>'passkey' AND EXISTS (
   SELECT FROM auth."scimUser" WHERE "userId"=NEW."userId" HAVING NOT bool_or(active))
 THEN RAISE EXCEPTION 'Inactive directory'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER directory_check BEFORE INSERT ON "session"
 FOR EACH ROW EXECUTE FUNCTION check_directory();

CREATE OR REPLACE FUNCTION directory_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NOT OLD.active OR NEW.active) THEN RETURN NULL; END IF;
 IF TG_OP='DELETE' AND NOT OLD.active THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT FROM auth."user" WHERE id=OLD."userId") THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(OLD."userId",1));
 PERFORM public.signin_remove(OLD."connectionId",OLD."userId");
 DELETE FROM auth."session" WHERE "userId"=OLD."userId";
 RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION end_sessions(person uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE n integer; uid text;
BEGIN
 uid:=public.signin_subject(person,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(uid,1));
 DELETE FROM auth."session" WHERE "userId"=uid;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;
