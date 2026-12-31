-- Remember which people only ever existed as an entry of one directory. Until their
-- first login that directory may pause, delete and make the entry again.
CREATE TABLE directory_origin (
 uid text PRIMARY KEY REFERENCES "user" ON DELETE CASCADE, connection text NOT NULL
);
CREATE FUNCTION directory_unused(connection_id text, who text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT FROM auth.directory_origin o JOIN auth."user" u ON u.id=o.uid
   WHERE o.uid=who AND o.connection=connection_id AND NOT u."emailVerified")
$$;
GRANT EXECUTE ON FUNCTION directory_unused(text,text) TO signin_runtime;

CREATE OR REPLACE FUNCTION bind_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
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
     INSERT INTO auth.directory_origin VALUES(NEW."userId",NEW."connectionId");
   ELSIF verified AND ((scope->>'member')::boolean OR (scope->>'returning')::boolean) THEN
     -- The organization asked for this person again. Joining still takes an invitation.
     PERFORM public.signin_return(NEW."connectionId",NEW."userId");
   ELSIF NOT auth.directory_unused(NEW."connectionId",NEW."userId") THEN
     RAISE EXCEPTION 'Membership required';
   END IF;
 END IF;
 IF (TG_OP='INSERT' OR NOT OLD.active) AND auth.directory_unused(NEW."connectionId",NEW."userId") THEN
   INSERT INTO auth.pending_company VALUES(NEW."userId",NEW.id) ON CONFLICT DO NOTHING;
 END IF;
 RETURN NEW;
END $$;

-- The first login of any kind makes the person their own.
CREATE FUNCTION directory_used() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 DELETE FROM auth.directory_origin WHERE uid=NEW."userId";
 RETURN NULL;
END $$;
CREATE TRIGGER directory_used AFTER INSERT ON "session"
 FOR EACH ROW EXECUTE FUNCTION directory_used();
