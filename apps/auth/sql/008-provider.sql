-- Browser proof is independent of the signed provider response and of
-- third party cookie defaults. A link additionally belongs to a live session.
CREATE TABLE provider_intent (
 digest text PRIMARY KEY, provider text NOT NULL, request_id text,
 sid text REFERENCES "session" ON DELETE CASCADE, org uuid,
 expires_at timestamptz NOT NULL,
 CHECK ((sid IS NULL) = (org IS NULL))
);
CREATE INDEX intent_expiry ON provider_intent(expires_at);
GRANT INSERT,DELETE,SELECT ON provider_intent TO signin_runtime;

-- Recheck first login under the same lock as session creation and removal.
CREATE FUNCTION complete_first_company() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE address text;
BEGIN
 IF EXISTS(SELECT FROM auth.pending_company p JOIN auth."scimUser" d ON p.source=d.id
   WHERE p.uid=NEW."userId" AND public.signin_directory_scope(d."connectionId",p.uid)->>'provider'=NEW."providerId") THEN
   PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
   SELECT email INTO STRICT address FROM auth."user" WHERE id=NEW."userId" FOR UPDATE;
   IF auth.first_company(address,NEW."providerId") IS DISTINCT FROM NEW."userId"
     THEN RAISE EXCEPTION 'Company login no longer pending'; END IF;
   UPDATE auth."user" SET "emailVerified"=true WHERE id=NEW."userId";
   DELETE FROM auth.pending_company WHERE uid=NEW."userId";
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER verified_first BEFORE INSERT ON account
 FOR EACH ROW EXECUTE FUNCTION complete_first_company();
