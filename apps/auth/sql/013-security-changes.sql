-- During the move the old service still accepts an old password. Someone who sets a
-- password, turns two-step on or changes address here expects that to protect them,
-- so end the old way in, and browsers that are only remembered, with the change.
CREATE FUNCTION security_changed() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE who text;
BEGIN
 IF TG_TABLE_NAME='user' THEN who:=NEW.id; ELSE who:=NEW."userId"; END IF;
 PERFORM public.signin_retire(who);
 DELETE FROM auth.known_browser WHERE uid=who AND sid IS NULL;
 RETURN NULL;
END $$;
CREATE TRIGGER password_set AFTER INSERT ON account FOR EACH ROW
 WHEN (NEW.password IS NOT NULL) EXECUTE FUNCTION security_changed();
CREATE TRIGGER password_changed AFTER UPDATE OF password ON account FOR EACH ROW
 WHEN (NEW.password IS DISTINCT FROM OLD.password) EXECUTE FUNCTION security_changed();
CREATE TRIGGER two_step_on AFTER UPDATE OF "twoFactorEnabled" ON "user" FOR EACH ROW
 WHEN (NEW."twoFactorEnabled" AND OLD."twoFactorEnabled" IS NOT TRUE)
 EXECUTE FUNCTION security_changed();
CREATE TRIGGER address_changed AFTER UPDATE OF email ON "user" FOR EACH ROW
 WHEN (lower(NEW.email)<>lower(OLD.email)) EXECUTE FUNCTION security_changed();
