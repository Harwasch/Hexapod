-- A company login lasts as long as the membership behind it. The application's
-- membership triggers call this inside the transaction that ends the membership.
CREATE FUNCTION end_company(uid text, pid text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(uid,1));
 DELETE FROM auth.account WHERE "userId"=uid AND "providerId"=pid;
 DELETE FROM auth."session" WHERE "userId"=uid AND split_part(method,'sso:',2)=pid;
END $$;
DO $$ DECLARE app name;
BEGIN
 SELECT pg_get_userbyid(relowner) INTO STRICT app FROM pg_class WHERE oid='public.memberships'::regclass;
 EXECUTE format('GRANT USAGE ON SCHEMA auth TO %I',app);
 EXECUTE format('GRANT EXECUTE ON FUNCTION auth.end_company(text,text) TO %I',app);
END $$;

CREATE FUNCTION company_member(uid text, pid text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT public.signin_company(uid,pid)
$$;
GRANT EXECUTE ON FUNCTION company_member(text,text) TO signin_runtime;

-- Both writes of a company login wait for a departure in progress and see its result.
CREATE FUNCTION check_company() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF NEW."providerId" IN ('credential','google','apple') THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
 IF NOT public.signin_company(NEW."userId",NEW."providerId")
   THEN RAISE EXCEPTION 'Membership ended'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER company_member BEFORE INSERT ON account
 FOR EACH ROW EXECUTE FUNCTION check_company();
CREATE OR REPLACE FUNCTION check_directory() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE pid text:=split_part(NEW.method,'sso:',2);
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW."userId",1));
 DELETE FROM auth.pending_company WHERE uid=NEW."userId";
 IF pid<>'' AND (NOT public.signin_company(NEW."userId",pid)
   OR EXISTS (SELECT FROM auth."scimUser" d WHERE d."userId"=NEW."userId" AND NOT d.active
     AND pid=public.signin_directory_scope(d."connectionId",d."userId")->>'provider'))
 THEN RAISE EXCEPTION 'Inactive company membership'; END IF;
 RETURN NEW;
END $$;

-- Take the team before the login lock, the order every other departure uses.
CREATE OR REPLACE FUNCTION directory_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
DECLARE pid text;
BEGIN
 IF TG_OP='UPDATE' AND (NOT OLD.active OR NEW.active) THEN RETURN NULL; END IF;
 IF TG_OP='DELETE' AND NOT OLD.active THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT FROM auth."user" WHERE id=OLD."userId") THEN RETURN NULL; END IF;
 pid:=public.signin_directory_scope(OLD."connectionId",OLD."userId")->>'provider';
 PERFORM public.signin_remove(OLD."connectionId",OLD."userId");
 PERFORM auth.end_company(OLD."userId",pid);
 DELETE FROM auth.pending_company WHERE uid=OLD."userId";
 RETURN NULL;
END $$;
