"""Bind verified identities to people and keep revocation independent of JWT expiry."""

from alembic import op
from app import account_migration as online

revision = "0078_signin"
down_revision = "0077_organizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    online.boundary()
    online.step(_schema, "accounts IN SHARE ROW EXCLUSIVE")


def _schema() -> None:
    # Keep a tombstone even when the person goes away. A dangling identity must
    # never turn into a new signup. Only the move can attach a second issuer.
    op.execute("""
    CREATE TABLE signin_links(
        principal_id varchar(64) PRIMARY KEY, person_id uuid NOT NULL,
        subject text NOT NULL, hosted boolean NOT NULL, revoked boolean DEFAULT false NOT NULL
    );
    CREATE UNIQUE INDEX signin_one_user ON signin_links(subject) WHERE hosted;
    CREATE UNIQUE INDEX signin_one_person ON signin_links(person_id) WHERE hosted;
    CREATE INDEX signin_person ON signin_links(person_id);
    CREATE TABLE signin_sessions(
        sid text PRIMARY KEY, subject text NOT NULL, login_at timestamptz NOT NULL,
        expires_at timestamptz NOT NULL, method text NOT NULL
    );
    CREATE INDEX signin_subject ON signin_sessions(subject);
    CREATE TABLE signin_recovery(subject text PRIMARY KEY);
    CREATE TABLE signin_policy(
        account_id uuid PRIMARY KEY REFERENCES accounts ON DELETE CASCADE,
        require_two boolean DEFAULT false NOT NULL, require_company boolean DEFAULT false NOT NULL,
        verified_domain text, provider text UNIQUE, directory text UNIQUE, entitled_plan text,
        CHECK (NOT require_company OR (provider IS NOT NULL AND verified_domain IS NOT NULL))
    );
    CREATE TABLE signin_removed(
        account_id uuid REFERENCES accounts ON DELETE CASCADE, person_id uuid,
        removed_at timestamptz DEFAULT now() NOT NULL,
        PRIMARY KEY(account_id,person_id)
    )
    """)
    op.execute("""
    CREATE FUNCTION signin_fresh(action text, session_id text, legacy_time bigint DEFAULT NULL) RETURNS boolean
    LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
        SELECT action IN ('delete','email','password','disable','transfer') AND EXISTS (
          SELECT FROM (
            SELECT extract(epoch FROM login_at) AS stamp FROM public.signin_sessions
              WHERE sid=session_id AND expires_at>statement_timestamp()
            UNION ALL SELECT legacy_time WHERE session_id IS NULL
          ) AS proof
          WHERE stamp > extract(epoch FROM statement_timestamp())-300
            AND stamp <= extract(epoch FROM statement_timestamp()))
    $$
    """)
    op.execute("""
    CREATE FUNCTION signin_plan(tenant public.accounts) RETURNS text
    LANGUAGE sql STABLE SET search_path=pg_catalog AS $$ SELECT tenant.plan $$;
    CREATE FUNCTION signin_requirement(org uuid, member_role text, login_method text, address text)
    RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
      SELECT CASE WHEN require_company AND NOT coalesce(
            (member_role='owner' AND login_method='passkey')
            OR (login_method IN ('sso:'||provider,'totp:sso:'||provider,'backup:sso:'||provider)
                AND public.signin_plan(a)=entitled_plan AND address IS NOT NULL
                AND lower(split_part(address,'@',2))=verified_domain),false)
          THEN 'company_login_required'
          WHEN require_two AND split_part(login_method,':',1) NOT IN ('totp','backup','passkey')
          THEN 'two_step_required' END
        FROM public.signin_policy p JOIN public.accounts a ON a.id=p.account_id WHERE p.account_id=org
    $$;
    CREATE FUNCTION signin_allowed(org uuid, member_role text, login_method text, address text)
    RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
      SELECT public.signin_requirement(org,member_role,login_method,address) IS NULL
    $$
    """)
    # A migration administrator grants only the auth migrator EXECUTE on these
    # routines. Inputs refer to immutable directory bindings or live sessions.
    op.execute("""
    CREATE FUNCTION signin_provider(pid text,domain_name text) RETURNS boolean
    LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
      SELECT EXISTS(SELECT FROM public.signin_policy p JOIN public.accounts a ON a.id=p.account_id
        WHERE provider=pid AND verified_domain=lower(domain_name) AND public.signin_plan(a)=p.entitled_plan
          AND a.deleted_at IS NULL AND a.suspended_at IS NULL)
    $$;
    REVOKE ALL ON FUNCTION signin_provider(text,text) FROM PUBLIC
    """)
    op.execute("""
    CREATE FUNCTION signin_directory(connection text) RETURNS boolean
    LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
      SELECT EXISTS(SELECT FROM public.signin_policy p JOIN public.accounts a ON a.id=p.account_id
        WHERE directory=connection AND public.signin_plan(a)=p.entitled_plan
          AND a.deleted_at IS NULL AND a.suspended_at IS NULL)
    $$;
    REVOKE ALL ON FUNCTION signin_directory(text) FROM PUBLIC
    """)
    op.execute("""
    CREATE FUNCTION signin_directory_scope(connection text,uid text) RETURNS jsonb
    LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
      SELECT jsonb_build_object('domain',policy.verified_domain,'provider',policy.provider,
        'member',EXISTS(SELECT FROM public.signin_links l JOIN public.people p ON l.person_id=p.id
           JOIN public.memberships m ON m.person_id=p.id WHERE m.account_id=policy.account_id
             AND l.hosted AND l.subject=uid AND NOT l.revoked AND p.deleted_at IS NULL),
        'returning',EXISTS(SELECT FROM public.signin_links l JOIN public.people p ON l.person_id=p.id
           JOIN public.signin_removed r ON r.person_id=p.id WHERE r.account_id=policy.account_id
             AND l.hosted AND l.subject=uid AND NOT l.revoked AND p.deleted_at IS NULL))
      FROM public.signin_policy policy WHERE directory=connection AND public.signin_directory(connection)
    $$;
    REVOKE ALL ON FUNCTION signin_directory_scope(text,text) FROM PUBLIC;
    CREATE FUNCTION signin_members(org uuid) RETURNS SETOF text
    LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
      SELECT l.subject FROM public.memberships m LEFT JOIN public.signin_links l
        ON l.person_id=m.person_id AND l.hosted AND NOT l.revoked
        WHERE m.account_id=org
    $$;
    REVOKE ALL ON FUNCTION signin_members(uuid) FROM PUBLIC;
    CREATE FUNCTION signin_remove(connection text, uid text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    DECLARE org uuid; person uuid; address text; principal text; replacement uuid; since timestamptz; why text;
    BEGIN
      SELECT a.id INTO STRICT org FROM public.signin_policy p JOIN public.accounts a ON a.id=p.account_id
        WHERE p.directory=connection FOR UPDATE OF a;
      SELECT p.id,p.email,p.principal_id INTO person,address,principal FROM public.signin_links l
        JOIN public.people p ON l.person_id=p.id WHERE l.hosted AND l.subject=uid FOR UPDATE OF p;
      IF person IS NULL THEN RETURN; END IF;
      IF EXISTS(SELECT FROM public.memberships WHERE account_id=org AND person_id=person AND role='owner')
         AND NOT EXISTS(SELECT FROM public.memberships m JOIN public.people p ON m.person_id=p.id
           WHERE m.account_id=org AND m.person_id<>person AND m.role='owner' AND p.deleted_at IS NULL)
      THEN
        UPDATE public.accounts SET owner_required=true WHERE id=org;
        INSERT INTO public.audit_events(account_id,actor_kind,action,target_id)
          VALUES(org,'system','organization.owner_required',org);
      END IF;
      INSERT INTO public.signin_removed VALUES(org,person)
        ON CONFLICT(account_id,person_id) DO UPDATE SET removed_at=now();
      DELETE FROM public.memberships WHERE account_id=org AND person_id=person;
      WITH ended AS (
        UPDATE public.place_keys SET revoked_at=now()
          WHERE owner_id=org AND issued_by=person AND revoked_at IS NULL RETURNING id
      ) INSERT INTO public.audit_events(account_id,actor_kind,action,target_id)
        SELECT org,'system','key.revoked',id FROM ended;
      WITH withdrawn AS (
        DELETE FROM public.organization_invites
          WHERE account_id=org AND (email=lower(address) OR invited_by=person) RETURNING id
      ) INSERT INTO public.audit_events(account_id,actor_kind,action,target_id)
        SELECT org,'system','invite.revoked',id FROM withdrawn;
      DELETE FROM public.place_shares WHERE account_id=org AND (person_id=person OR email=lower(address));
      UPDATE public.accounts SET principal_id=NULL,email=NULL,kind='team'
        WHERE id=org AND principal_id=principal AND deleted_at IS NULL
        RETURNING suspended_at,suspension_reason INTO since,why;
      IF FOUND AND EXISTS(SELECT FROM public.people WHERE id=person AND deleted_at IS NULL) THEN
        replacement:=gen_random_uuid();
        -- The new home keeps the suspension, as every other way out does.
        INSERT INTO public.accounts(id,created_at,principal_id,email,age_confirmed_at,age_minimum,
            suspended_at,suspension_reason)
          SELECT replacement,now(),principal_id,email,age_confirmed_at,age_minimum,since,why
          FROM public.people WHERE id=person;
        INSERT INTO public.memberships(account_id,person_id,role,joined_at)
          VALUES(replacement,person,'owner',now());
        UPDATE public.people SET legacy_account_id=replacement,last_account_id=replacement WHERE id=person;
        INSERT INTO public.audit_events(account_id,actor_kind,action,target_id)
          VALUES(replacement,'system','organization.created',replacement),
                (replacement,'system','membership.joined',person);
      END IF;
      INSERT INTO public.audit_events(account_id,actor_kind,action,target_id)
        VALUES(org,'system','directory.removed',person);
    END $$;
    REVOKE ALL ON FUNCTION signin_remove(text,text) FROM PUBLIC;
    -- Only something the organization makes after a removal ends it: a new
    -- invitation or a new directory entry. Neither gives access by itself.
    CREATE FUNCTION signin_return(connection text, uid text) RETURNS void
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
      DELETE FROM public.signin_removed r USING public.signin_policy policy,public.signin_links l
        WHERE policy.directory=connection AND r.account_id=policy.account_id
          AND l.hosted AND l.subject=uid AND r.person_id=l.person_id
    $$;
    REVOKE ALL ON FUNCTION signin_return(text,text) FROM PUBLIC
    """)
    op.execute("""
    CREATE FUNCTION signin_context(session_id text, org uuid, change text DEFAULT NULL, enabled boolean DEFAULT NULL)
    RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    DECLARE person uuid; member_role text; policy public.signin_policy%ROWTYPE;
            current_plan text; login_method text; address text; frozen boolean;
    BEGIN
      IF change IS NOT NULL THEN PERFORM FROM public.accounts WHERE id=org FOR UPDATE; END IF;
      SELECT p.id,m.role,public.signin_plan(a),s.method,p.email,a.suspended_at IS NOT NULL
        INTO person,member_role,current_plan,login_method,address,frozen
        FROM public.signin_sessions s JOIN public.signin_links l ON l.subject=s.subject AND l.hosted
        JOIN public.people p ON p.id=l.person_id JOIN public.memberships m ON m.person_id=p.id
        JOIN public.accounts a ON a.id=m.account_id
        WHERE s.sid=session_id AND s.expires_at>now() AND NOT l.revoked AND p.deleted_at IS NULL
          AND a.deleted_at IS NULL AND a.id=org AND p.age_confirmed_at IS NOT NULL;
      IF person IS NULL THEN RETURN NULL; END IF;
      SELECT * INTO policy FROM public.signin_policy WHERE account_id=org;
      IF NOT public.signin_allowed(org,member_role,login_method,address) THEN
        IF change IS NOT NULL THEN RETURN '{"denied": true}'; END IF;
        RETURN jsonb_build_object('person',person,'org',org,'owner',false,'suspended',frozen,
          'provider',CASE WHEN policy.entitled_plan=current_plan THEN policy.provider END,
          'missing',public.signin_requirement(org,member_role,login_method,address));
      END IF;
      IF change='lock' THEN change:=NULL; END IF;
      IF change IS NOT NULL THEN
        IF frozen OR member_role<>'owner' OR change NOT IN ('requireTwoStep','requireCompany')
           OR NOT public.signin_fresh('transfer',session_id) THEN RETURN '{"denied": true}'; END IF;
        INSERT INTO public.signin_policy(account_id) VALUES(org) ON CONFLICT DO NOTHING;
        UPDATE public.signin_policy SET
          require_two=CASE WHEN change='requireTwoStep' THEN enabled ELSE require_two END,
          require_company=CASE WHEN change='requireCompany' THEN enabled ELSE require_company END
          WHERE account_id=org AND (change='requireTwoStep' OR NOT enabled OR
            (entitled_plan=current_plan AND verified_domain IS NOT NULL AND provider IS NOT NULL));
        IF NOT FOUND THEN RETURN '{"denied": true}'; END IF;
        INSERT INTO public.audit_events(account_id,actor_kind,actor_id,action,target_id)
          VALUES(org,'person',person,'policy.'||change,org);
      END IF;
      SELECT * INTO policy FROM public.signin_policy WHERE account_id=org;
      RETURN jsonb_strip_nulls(jsonb_build_object(
        'person',person,'org',org,'suspended',frozen,'owner',member_role='owner',
        'provider',CASE WHEN policy.entitled_plan=current_plan THEN policy.provider END,
        'policy',CASE WHEN member_role='owner' THEN jsonb_build_object(
          'requireTwoStep',coalesce(policy.require_two,false),
          'requireCompany',coalesce(policy.require_company,false),
          'company',CASE WHEN policy.entitled_plan=current_plan THEN policy.verified_domain END,
          'directory',CASE WHEN policy.entitled_plan=current_plan THEN policy.directory END) END));
    END $$;
    REVOKE ALL ON FUNCTION signin_context(text,uuid,text,boolean) FROM PUBLIC
    """)
    op.execute("""
    CREATE FUNCTION signin_due() RETURNS SETOF text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
      SELECT l.subject FROM public.signin_links l JOIN public.people p ON l.person_id=p.id
        WHERE l.hosted AND p.deleted_at<=now()-interval '7 days'
    $$;
    REVOKE ALL ON FUNCTION signin_due() FROM PUBLIC;
    CREATE FUNCTION signin_subject(person uuid, erase boolean) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    DECLARE uid text;
    BEGIN
      IF erase AND NOT EXISTS(SELECT FROM public.people WHERE id=person
                              AND deleted_at <= now()-interval '7 days')
        THEN RAISE EXCEPTION 'Erasure is not due'; END IF;
      UPDATE public.signin_links SET revoked=true WHERE person_id=person AND (erase OR NOT hosted);
      SELECT subject INTO uid FROM public.signin_links WHERE person_id=person AND hosted;
      RETURN uid;
    END $$;
    REVOKE ALL ON FUNCTION signin_subject(uuid,boolean) FROM PUBLIC
    """)
    # A security change on the new service ends the way in through the old one.
    op.execute("""
    CREATE FUNCTION signin_retire(uid text) RETURNS void
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
      UPDATE public.signin_links SET revoked=true WHERE NOT hosted AND NOT revoked
        AND person_id=(SELECT person_id FROM public.signin_links WHERE hosted AND subject=uid)
    $$;
    REVOKE ALL ON FUNCTION signin_retire(text) FROM PUBLIC
    """)
    op.execute("""
    CREATE FUNCTION signin_owners(org uuid) RETURNS SETOF text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
      SELECT l.subject FROM public.memberships m LEFT JOIN public.signin_links l
        ON l.person_id=m.person_id AND l.hosted AND NOT l.revoked
        WHERE m.account_id=org AND role='owner'
    $$;
    REVOKE ALL ON FUNCTION signin_owners(uuid) FROM PUBLIC
    """)

    op.execute("""
    CREATE FUNCTION signin_company(uid text, pid text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
      -- Before the app is first opened there is no person and nothing private yet.
      SELECT (NOT EXISTS(SELECT FROM public.signin_links WHERE hosted AND subject=uid)
          AND EXISTS(SELECT FROM public.signin_policy policy JOIN public.accounts a ON a.id=policy.account_id
                     WHERE policy.provider=pid AND public.signin_plan(a)=policy.entitled_plan
                     AND a.deleted_at IS NULL AND a.suspended_at IS NULL))
        OR EXISTS(SELECT FROM public.signin_links l JOIN public.people p ON p.id=l.person_id
           JOIN public.memberships m ON m.person_id=p.id JOIN public.accounts a ON a.id=m.account_id
           JOIN public.signin_policy policy ON policy.account_id=a.id
           WHERE l.hosted AND l.subject=uid AND NOT l.revoked AND p.deleted_at IS NULL
             AND a.deleted_at IS NULL AND policy.provider=pid
             AND a.suspended_at IS NULL AND public.signin_plan(a)=policy.entitled_plan)
    $$;
    REVOKE ALL ON FUNCTION signin_company(text,text) FROM PUBLIC;
    -- Any way out of a team ends its login in the same transaction. The sign-in
    -- schema is optional, so look its routine up instead of depending on it.
    CREATE FUNCTION signin_departed(org uuid, person uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    DECLARE uid text; pid text;
    BEGIN
      IF NOT EXISTS(SELECT FROM pg_proc f JOIN pg_namespace n ON n.oid=f.pronamespace
                    WHERE n.nspname='auth' AND f.proname='end_company') THEN RETURN; END IF;
      -- The team's own provider, and any login whose provider left the policy first.
      FOR uid,pid IN SELECT DISTINCT l.subject,found.pid FROM public.signin_links l
          LEFT JOIN public.memberships m ON m.person_id=l.person_id AND m.account_id=org
          CROSS JOIN LATERAL (
            SELECT provider AS pid FROM public.signin_policy WHERE account_id=org AND provider IS NOT NULL
            UNION SELECT split_part(s.method,'sso:',2) FROM public.signin_sessions s
              WHERE s.subject=l.subject AND strpos(s.method,'sso:')>0
                AND NOT public.signin_company(l.subject,split_part(s.method,'sso:',2))) found
          WHERE l.hosted AND (l.person_id=person OR (person IS NULL AND m.person_id IS NOT NULL))
          ORDER BY l.subject,found.pid
      LOOP EXECUTE 'SELECT auth.end_company($1,$2)' USING uid,pid; END LOOP;
    END $$;
    REVOKE ALL ON FUNCTION signin_departed(uuid,uuid) FROM PUBLIC;
    CREATE FUNCTION signin_left() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    BEGIN PERFORM public.signin_departed(OLD.account_id,OLD.person_id); RETURN NULL; END $$;
    CREATE TRIGGER signin_left AFTER DELETE ON memberships
      FOR EACH ROW EXECUTE FUNCTION signin_left();
    CREATE FUNCTION signin_closed() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
    BEGIN PERFORM public.signin_departed(NEW.id,NULL); RETURN NULL; END $$;
    CREATE TRIGGER signin_closed AFTER UPDATE OF deleted_at ON accounts
      FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
      EXECUTE FUNCTION signin_closed()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER signin_left ON memberships; DROP TRIGGER signin_closed ON accounts")
    for f in (
        "signin_left",
        "signin_closed",
        "signin_departed",
        "signin_company",
        "signin_retire",
        "signin_return",
        "signin_subject",
        "signin_due",
        "signin_owners",
        "signin_context",
        "signin_members",
        "signin_directory_scope",
        "signin_remove",
        "signin_provider",
        "signin_directory",
        "signin_allowed",
        "signin_requirement",
        "signin_plan",
        "signin_fresh",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {f}")
    for table in (
        "signin_removed",
        "signin_policy",
        "signin_sessions",
        "signin_links",
        "signin_recovery",
    ):
        op.drop_table(table)
