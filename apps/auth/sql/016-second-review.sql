-- Subjects the operator left out of the move: never opened, or deleted. The way back
-- may set their old rows aside when someone else now holds the address.
CREATE TABLE skipped (subject text PRIMARY KEY);

-- The provider may have left the policy before the person leaves the team. End every
-- company login that no membership stands behind any more.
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
 FOR pid IN SELECT DISTINCT split_part(method,'sso:',2) FROM auth."session"
     WHERE "userId"=OLD."userId" AND strpos(method,'sso:')>0
 LOOP
   IF NOT public.signin_company(OLD."userId",pid) THEN PERFORM auth.end_company(OLD."userId",pid); END IF;
 END LOOP;
 DELETE FROM auth.pending_company WHERE uid=OLD."userId";
 RETURN NULL;
END $$;
