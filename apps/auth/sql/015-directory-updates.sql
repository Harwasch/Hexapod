-- An entry keeps the address it was made with. Its person may since have changed
-- theirs, so an update is compared with the entry and only a new one with the person.
CREATE OR REPLACE FUNCTION bind_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE scope jsonb; address text; verified boolean; created_here boolean;
BEGIN
 scope:=public.signin_directory_scope(NEW."connectionId",NEW."userId");
 IF TG_OP='UPDATE' AND NOT NEW.active THEN RETURN NEW; END IF;
 SELECT email,"emailVerified",xmin=pg_current_xact_id()::xid INTO STRICT address,verified,created_here
   FROM auth."user" WHERE id=NEW."userId" FOR UPDATE;
 IF TG_OP='UPDATE' THEN address:=lower(OLD."primaryEmail"); END IF;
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
