-- A browser its person signed in with keeps its own allowance of tries, so that a
-- stranger who uses up an address does not keep them out. Store only a digest.
CREATE TABLE known_browser (
 digest text PRIMARY KEY,
 uid text NOT NULL REFERENCES "user" ON DELETE CASCADE,
 sid text,
 expires_at timestamptz NOT NULL
);
CREATE INDEX known_uid ON known_browser(uid);
CREATE INDEX known_sid ON known_browser(sid);
CREATE INDEX known_expiry ON known_browser(expires_at);
GRANT SELECT,INSERT,DELETE ON known_browser TO signin_runtime;
GRANT UPDATE(sid) ON known_browser TO signin_runtime;

-- Ending a login revokes its browser. Signing out detaches it first, and a login
-- that merely ran out leaves it.
CREATE FUNCTION revoke_browser() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF OLD."expiresAt">now() THEN DELETE FROM auth.known_browser WHERE sid=OLD.id;
 ELSE UPDATE auth.known_browser SET sid=NULL WHERE sid=OLD.id; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER browser_revoked AFTER DELETE ON "session"
 FOR EACH ROW EXECUTE FUNCTION revoke_browser();

CREATE OR REPLACE FUNCTION end_sessions(person uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE n integer; who text;
BEGIN
 who:=public.signin_subject(person,false);
 PERFORM pg_advisory_xact_lock(hashtextextended(who,1));
 DELETE FROM auth.known_browser WHERE uid=who;
 DELETE FROM auth."session" WHERE "userId"=who;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;
