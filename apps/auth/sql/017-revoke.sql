-- Restrict the queue to identities past the cancellation window.
CREATE FUNCTION pending_apple() RETURNS TABLE(id text, refresh text, access text)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
  SELECT a.id, a."refreshToken", a."accessToken" FROM auth.account a
    WHERE a."providerId"='apple' AND coalesce(a."refreshToken",a."accessToken") IS NOT NULL
      AND a."userId" IN (SELECT public.signin_due())
$$;
REVOKE ALL ON FUNCTION pending_apple() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION pending_apple() TO signin_runtime;

CREATE OR REPLACE FUNCTION erase_user(person uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE n integer; uid text;
BEGIN
 uid:=public.signin_subject(person,true);
 PERFORM 1 FROM auth."user" WHERE id=uid FOR UPDATE;
 PERFORM 1 FROM auth.account WHERE "userId"=uid AND "providerId"='apple' FOR UPDATE;
 IF EXISTS (SELECT FROM auth.account WHERE "userId"=uid AND "providerId"='apple'
   AND coalesce("refreshToken","accessToken") IS NOT NULL)
 THEN RAISE EXCEPTION 'Apple revocation pending'; END IF;
 DELETE FROM auth.imported WHERE subject=uid;
 DELETE FROM auth."user" WHERE id=uid;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;
