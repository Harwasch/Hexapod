-- A login may claim a second step only while that step exists. Ending the step,
-- by any path, ends every login of the person that could still claim it.
CREATE FUNCTION end_second_step() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE uid text;
BEGIN
 IF TG_TABLE_NAME='user' THEN uid:=NEW.id; ELSE uid:=OLD."userId"; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(uid,1));
 IF TG_TABLE_NAME='passkey' THEN
   DELETE FROM auth."session" WHERE "userId"=uid AND method='passkey'
     AND NOT EXISTS(SELECT FROM auth.passkey WHERE "userId"=uid AND tested);
 ELSE
   DELETE FROM auth."session" WHERE "userId"=uid;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER second_step_off AFTER UPDATE OF "twoFactorEnabled" ON "user" FOR EACH ROW
 WHEN (OLD."twoFactorEnabled" AND NEW."twoFactorEnabled" IS NOT TRUE)
 EXECUTE FUNCTION end_second_step();
-- An abandoned enrolment is not a second step yet.
CREATE TRIGGER second_step_gone AFTER DELETE ON "twoFactor" FOR EACH ROW
 WHEN (OLD.verified) EXECUTE FUNCTION end_second_step();
CREATE TRIGGER last_key_gone AFTER DELETE ON passkey FOR EACH ROW
 WHEN (OLD.tested) EXECUTE FUNCTION end_second_step();

CREATE FUNCTION check_second_step() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
 IF split_part(NEW.method,':',1) IN ('totp','backup')
    AND NOT EXISTS(SELECT FROM auth."user" WHERE id=NEW."userId" AND "twoFactorEnabled")
 THEN RAISE EXCEPTION 'No second step'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER second_step_check BEFORE INSERT ON "session"
 FOR EACH ROW EXECUTE FUNCTION check_second_step();
