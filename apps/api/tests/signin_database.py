"""Checks for the disposable local sign-in database, always rolled back."""

import os
import sys
from typing import Any
from urllib.parse import urlsplit

import psycopg

from tests.check_account_rules import mutate


def database_authority(rows: list[dict[str, Any]]) -> None:
    url = os.environ["AUTH_TEST_DATABASE_URL"]
    target = urlsplit(url)
    if (
        target.hostname != "127.0.0.1"
        or not target.path.startswith("/signin_test_")
        or target.query
        or target.fragment
    ):
        raise ValueError("Use an isolated loopback sign-in test database")
    with psycopg.connect(url, autocommit=True) as db:
        exercises(db, rows)


def exercises(db: psycopg.Connection[Any], rows: list[dict[str, Any]]) -> None:
    def q(statement: str) -> Any:
        return db.execute(statement)

    def val(statement: str) -> Any:
        return q(statement).fetchone()[0]

    def locks() -> None:
        # Each path must acquire its own transaction lock even when there is no prior session.
        for path, expr in [
            ("select auth.remove_key('absent','absent')", "hashtext('auth.recovery')::bigint"),
            (
                "select auth.security_info('absent',gen_random_uuid(),'requireTwoStep',true)",
                "hashtext('auth.recovery')::bigint",
            ),
            (
                # The two-step check takes the same lock, so look at this one without it.
                """ALTER TABLE auth."session" DISABLE TRIGGER second_step_check;
                INSERT INTO auth."user"(id,name,email,"emailVerified")
                    VALUES('a','first','first@example.com',true);
                INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt","updatedAt")
                VALUES('locked','a','locked',now(),'primary',now()+interval '1 hour',now())""",
                "hashtextextended('a',1)",
            ),
        ]:
            with db.transaction(force_rollback=True):
                q(path)
                assert val(f"""SELECT EXISTS(SELECT FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory'
        AND objid::bigint=(({expr}) & 4294967295))""")

    def suite() -> None:
        locks()

        def check(expr: str, expected: object = True) -> None:
            assert val("select " + expr) == expected, expr

        def fails(stmt: str, error: type[Exception] = psycopg.errors.RaiseException) -> None:
            try:
                with db.transaction(force_rollback=True):
                    q(stmt)
            except error:
                return
            raise AssertionError(stmt)

        org, who, alt, friend, scene = [str(val("select gen_random_uuid()")) for i in range(5)]
        q(f"""
     INSERT INTO public.accounts(id,created_at,kind) VALUES('{org}',now(),'team'),('{alt}',now(),'team');
     INSERT INTO public.people(id,principal_id,email,created_at,age_confirmed_at) VALUES
     ('{who}','first','first@example.com',now(),now()),('{friend}','second','second@example.com',now(),now());
     INSERT INTO public.signin_links VALUES('first','{who}','a',true,false),('second','{friend}','b',
            true,false),('legacy','{who}','alias',false,false);
     INSERT INTO public.memberships VALUES('{org}','{who}','owner',now());
     INSERT INTO public.signin_policy(account_id,verified_domain,provider,directory,entitled_plan)
     VALUES('{org}','example.com','office','company','default');
     INSERT INTO auth."user"(id,name,email,"emailVerified") VALUES('a','first','first@example.com',
            true),('b','second','second@example.com',true);
     INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt","updatedAt")
     VALUES('one','a','fixture',now(),'primary',now()+interval '1 hour',now());
     """)

        with db.transaction(force_rollback=True):
            check("NOT EXISTS (SELECT FROM signin_due() WHERE signin_due='a')")
            q(f"UPDATE people SET deleted_at=now()-interval '8 days' WHERE id='{who}'")
            check("EXISTS (SELECT FROM signin_due() WHERE signin_due='a')")
        with db.transaction(force_rollback=True):
            q("SET LOCAL teloverse.billing='test'")
            q("""UPDATE accounts SET billing_state='{"test":{"plan":"other"}}'""")
            check("signin_directory_scope('company','a') IS NULL")
            check("signin_company('a','office')", False)
            check("signin_company('unopened','office')", False)
        check("(signin_directory_scope('company','alias')->>'member')::boolean", False)

        def context(
            suffix: str = "", sid: str = "one", account: str = org, func: str = "signin_context"
        ) -> Any:
            return val(f"select {func}('{sid}','{account}'{suffix})")

        def security(suffix: str = "") -> Any:
            return context(suffix, func="auth.security_info")

        # Check individual decisions in the authorization routines, including
        # callers that don't use the HTTP adapter.
        assert security()["policy"].get("unlinkedMembers") == 1
        with db.transaction(force_rollback=True):
            q("""INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt")
          VALUES ('proof','a','office','sample',now())""")
            assert security()["policy"].get("unlinkedMembers") == 0
            q(f"INSERT INTO memberships VALUES('{org}','{friend}','viewer',now())")
            assert security()["policy"].get("unlinkedMembers") == 1
            q("UPDATE signin_links SET revoked=true WHERE subject='a'")
            check("(auth.directory_scope('company','a')->>'member')::boolean", False)
        check("(auth.directory_scope('company','a')->>'member')::boolean")
        check("(auth.directory_scope('company','b')->>'member')::boolean", False)
        check("auth.directory_scope('unknown','a') IS NULL")
        with db.transaction(force_rollback=True):
            q("UPDATE people SET deleted_at=now()")
            check("(auth.directory_scope('company','a')->>'member')::boolean", False)
        with db.transaction(force_rollback=True):
            q("UPDATE signin_policy SET require_company=true")
            q("UPDATE accounts SET plan='other'")
            assert context().get("provider") is None
        with db.transaction(force_rollback=True):
            q("UPDATE accounts SET plan='other'")
            assert "provider" not in context()
        with db.transaction(force_rollback=True):
            q(f"UPDATE accounts SET principal_id='first' WHERE id='{org}'")
            q(f"UPDATE people SET legacy_account_id='{org}' WHERE id='{who}'")
            q("UPDATE accounts SET suspended_at=now()-interval '1 day',suspension_reason='review'")
            q("SELECT signin_remove('company','a')")
            check(
                f"owner_required AND kind='team' AND principal_id IS NULL FROM accounts WHERE id='{org}'"
            )
            check(
                f"""exists(SELECT FROM people p JOIN accounts a ON a.id=p.legacy_account_id JOIN
            memberships m ON a.id=m.account_id AND p.id=m.person_id WHERE p.id='{who}' AND
            a.kind='personal' AND m.role='owner' AND a.principal_id=p.principal_id AND
            a.suspended_at<now() AND a.suspension_reason='review')"""
            )
        with db.transaction(force_rollback=True):
            q(
                """INSERT INTO auth.verification VALUES('v','sign-in-otp-first@example.com','fixture',
            now(),now(),now())"""
            )
            q("""UPDATE auth."user" SET email='changed@example.com' WHERE id='a'""")
            check("exists(select from auth.verification where id='v')", False)
        # Simulate existing people by writing their last update in a separate subtransaction.
        source = """INSERT INTO auth."scimUser" VALUES('test','company','company','b','scope',
            'second@example.com','index','second@example.com','w','e','display','format',NULL,NULL,
            '[]',NULL,NULL,NULL,true,'id',now(),now())"""
        for member, verified in [(False, True), (True, False)]:
            with db.transaction(force_rollback=True):
                if member:
                    q(f"INSERT INTO memberships VALUES('{org}','{friend}','viewer',now())")
                q(f"""UPDATE auth."user" SET "emailVerified"={verified} WHERE id='b'""")
                fails(source)
        with db.transaction(force_rollback=True):
            q("""UPDATE accounts SET suspended_at=now()""")
            fails(source)
        with db.transaction(force_rollback=True):
            q(f"INSERT INTO memberships VALUES('{org}','{friend}','viewer',now())")
            q("""UPDATE auth."user" SET email='second@sub.example.com' WHERE id='b'""")
            fails(source.replace("second@example.com", "second@sub.example.com"))
        with db.transaction(force_rollback=True):
            q(
                """INSERT INTO auth.verification VALUES('v','example','first@example.com',now(),now(),now())"""
            )
            q("""UPDATE auth."user" SET email='new@example.com' WHERE id='a'""")
            check("exists(select from auth.verification where id='v')", False)

        # A company login lasts exactly as long as the membership behind it.
        with db.transaction(force_rollback=True):
            check("signin_company('a','office')")
            check("signin_company('a','other')", False)
            check("signin_company('b','office')", False)
            check("signin_company('unopened','office')")
            check("auth.company_member('b','office')", False)
            for update in [
                "UPDATE people SET deleted_at=now()",
                "UPDATE signin_links SET revoked=true WHERE hosted",
                f"UPDATE signin_policy SET account_id='{alt}'",
                "UPDATE accounts SET deleted_at=now()",
            ]:
                with db.transaction(force_rollback=True):
                    q(update)
                    check("signin_company('a','office')", False)
            connect = """INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt")
                VALUES('{0}-{1}','{0}','{1}','{0}-{1}',now())"""
            login = """INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt",
                "updatedAt") VALUES('{0}-{1}','{0}','{0}-{1}',now(),'{1}',now()+interval '1 hour',now())"""
            fails(connect.format("b", "office"))
            fails(login.format("b", "sso:office"))
            for uid in ["a", "b"]:
                q(connect.format(uid, "google"))
                q(login.format(uid, "primary"))
            q(f"INSERT INTO memberships VALUES('{org}','{friend}','viewer',now())")
            check("signin_company('b','office')")
            for uid in ["a", "b"]:
                q(connect.format(uid, "office"))
                q(login.format(uid, "sso:office"))

            def ways(uid: str) -> Any:
                return val(f"""SELECT (SELECT count(*) FROM auth.account WHERE "userId"='{uid}')
                    +10*(SELECT count(*) FROM auth."session" WHERE "userId"='{uid}')""")

            # The operator may detach the provider first. Leaving still ends its sessions,
            # and only for whoever leaves.
            for detach in [
                "UPDATE signin_policy SET provider=NULL WHERE provider='office'",
                "UPDATE signin_policy SET provider='next' WHERE provider='office'",
                "DELETE FROM signin_policy WHERE provider='office'",
            ]:
                with db.transaction(force_rollback=True):
                    q(f"""INSERT INTO signin_policy(account_id,verified_domain,provider,entitled_plan)
                        VALUES('{alt}','second.example.com','second','default');
                        INSERT INTO memberships VALUES('{alt}','{friend}','viewer',now())""")
                    q(login.format("b", "sso:second"))
                    q(detach)
                    q(f"DELETE FROM memberships WHERE person_id='{friend}' AND account_id='{org}'")
                    check(
                        """string_agg("userId"||':'||method,' ' ORDER BY "userId",method) FROM auth."session"
                        WHERE id<>'one'""",
                        "a:primary a:sso:office b:primary b:sso:second",
                    )
            before = {uid: ways(uid) for uid in ["a", "b"]}
            for ending, ended in [
                (f"DELETE FROM memberships WHERE person_id='{friend}'", ["b"]),
                (f"UPDATE accounts SET deleted_at=now() WHERE id='{org}'", ["a", "b"]),
                (f"UPDATE accounts SET deleted_at=now() WHERE id='{alt}'", []),
                (f"UPDATE accounts SET suspended_at=now() WHERE id='{org}'", []),
            ]:
                with db.transaction(force_rollback=True):
                    q(ending)
                    for uid, had in before.items():
                        assert had - ways(uid) == (11 if uid in ended else 0), ending
        # Two-step proof lasts exactly as long as the second step.
        with db.transaction(force_rollback=True):
            login = """INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt",
                "updatedAt") VALUES('{0}{1}','{0}','{0}{1}',now(),'{1}',now()+interval '1 hour',now())"""
            for method in ["totp", "backup:sso:office"]:
                fails(login.format("a", method))
            q("""UPDATE auth."user" SET "twoFactorEnabled"=true""")
            q("""INSERT INTO auth."twoFactor"(id,secret,"backupCodes","userId",verified)
                VALUES('a','test','test','a',true),('b','test','test','b',false)""")
            q("""INSERT INTO auth.passkey(id,"userId","publicKey","credentialID",counter,
                "deviceType","backedUp") VALUES('a','a','t','a',0,'t',false),('b','a','t','b',0,'t',false)""")
            q("UPDATE auth.passkey SET counter=counter")
            for uid, method in [("a", "totp"), ("a", "passkey"), ("b", "backup"), ("b", "primary")]:
                q(login.format(uid, method))

            def left() -> Any:
                return val("""SELECT string_agg("userId"||':'||method,' ' ORDER BY "userId",method)
                    FROM auth."session" WHERE id<>'one'""")

            everything = "a:passkey a:totp b:backup b:primary"
            for ending, remains in [
                (
                    """UPDATE auth."user" SET "twoFactorEnabled"=false WHERE id='a'""",
                    "b:backup b:primary",
                ),
                ("""UPDATE auth."user" SET "twoFactorEnabled"=true""", everything),
                ("""DELETE FROM auth."twoFactor" WHERE id='a'""", "b:backup b:primary"),
                ("""DELETE FROM auth."twoFactor" WHERE id='b'""", everything),
                ("DELETE FROM auth.passkey WHERE id='a'", everything),
                ("DELETE FROM auth.passkey", "a:totp b:backup b:primary"),
            ]:
                with db.transaction(force_rollback=True):
                    q(ending)
                    assert left() == remains, ending
        # A directory may bring back whom it removed, or an entry nobody ever used.
        entry = """INSERT INTO auth."scimUser" VALUES('{0}','{1}','company','{2}','{0}',
            '{3}@example.com','{0}','{3}@example.com','w','e','display','format',NULL,NULL,
            '[]',NULL,NULL,NULL,true,'{0}',now(),now())"""
        with db.transaction(force_rollback=True):
            # Rewritten in a savepoint, people count as made before this transaction.
            aged = """UPDATE auth."user" SET name=name"""
            q(aged)
            returning = "(auth.directory_scope('company','b')->>'returning')::boolean"
            fails(entry.format("again", "company", "b", "second"))
            check(returning, False)
            q(f"INSERT INTO signin_removed VALUES('{alt}','{friend}'),('{org}','{who}')")
            check(returning, False)
            q(f"INSERT INTO signin_removed VALUES('{org}','{friend}',now()-interval '1 day')")
            check(returning)
            for update in [
                "UPDATE people SET deleted_at=now()",
                "UPDATE signin_links SET revoked=true WHERE hosted",
            ]:
                with db.transaction(force_rollback=True):
                    q(update)
                    check(returning, False)
            with db.transaction(force_rollback=True):
                q("SELECT signin_remove('company','b')")
                check(
                    f"removed_at=now() FROM signin_removed WHERE account_id='{org}' AND person_id='{friend}'"
                )
            try:
                q(entry.format("again", "company", "b", "second"))
            except psycopg.Error as error:
                raise AssertionError("a removed person cannot return") from error
            check(
                f"""(SELECT array_agg(account_id||':'||person_id ORDER BY person_id<>'{who}') FROM signin_removed)
                =ARRAY['{org}:{who}','{alt}:{friend}']"""
            )
            check(f"exists(SELECT FROM memberships WHERE person_id='{friend}')", False)
            # Invited again while the directory keeps them off: the team, not the company login.
            q("""UPDATE auth."scimUser" SET active=false WHERE id='again'""")
            q(f"INSERT INTO memberships VALUES('{org}','{friend}','viewer',now())")
            check("signin_company('b','office')")
            fails(login.format("b", "sso:office"))
            q("""UPDATE auth."scimUser" SET active=true WHERE id='again'""")
            q(login.format("b", "sso:office"))
        q("""INSERT INTO auth."user"(id,name,email,"emailVerified")
            VALUES('unused','Sample','unused@example.com',false)""")
        q(entry.format("first", "company", "unused", "unused"))
        with db.transaction(force_rollback=True):
            q(aged)
            unused = "auth.directory_unused('company','unused')"
            pending = "exists(SELECT FROM auth.pending_company WHERE uid='unused')"
            check(unused)
            check("auth.directory_unused('elsewhere','unused')", False)
            q("""UPDATE auth."scimUser" SET active=false""")
            check(pending, False)
            q("""UPDATE auth."scimUser" SET active=true""")
            check(pending)
            with db.transaction(force_rollback=True):
                q("""UPDATE auth."user" SET email='own@example.com' WHERE id='unused'""")
                try:
                    q("""UPDATE auth."scimUser" SET "displayName"='Changed'""")
                except psycopg.Error as error:
                    raise AssertionError("the entry can no longer be updated") from error
                fails("""UPDATE auth."scimUser" SET "primaryEmail"='own@example.com',
                    "userName"='own@example.com'""")
            q("""DELETE FROM auth."scimUser" WHERE id='first'""")
            with db.transaction(force_rollback=True):
                q("""UPDATE auth."user" SET "emailVerified"=true WHERE id='unused'""")
                check(unused, False)
            with db.transaction(force_rollback=True):
                q("""INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt","updatedAt")
                    VALUES('used','unused','used',now(),'primary',now()+interval '1 hour',now())""")
                check(unused, False)
                fails(entry.format("again", "company", "unused", "unused"))
        q("""DELETE FROM auth."user" WHERE id='unused'""")
        # A security change ends the old service's link, and only that person's.
        with db.transaction(force_rollback=True):
            q(f"INSERT INTO signin_links VALUES('second-old','{friend}','other-alias',false,false)")
            q("""INSERT INTO auth.known_browser VALUES('live','a','one',now()+interval '1 day'),
                ('kept','a',NULL,now()+interval '1 day'),('other','b',NULL,now()+interval '1 day')""")
            q("""INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt")
                VALUES('a','a','credential','a',now())""")

            def closed() -> Any:
                return val("""SELECT coalesce(string_agg(subject,' ' ORDER BY subject),'') FROM
                    public.signin_links WHERE revoked""") + val(
                    "SELECT '/'||string_agg(digest,' ' ORDER BY digest) FROM auth.known_browser"
                )

            assert closed() == "/kept live other"
            for change, closes in [
                ("""UPDATE auth.account SET password='x' WHERE id='a'""", True),
                (
                    """UPDATE auth.account SET "updatedAt"=now(),password=password WHERE id='a'""",
                    False,
                ),
                (
                    """INSERT INTO auth.account(id,"userId","providerId","accountId",password,"updatedAt")
                    VALUES('n','a','other','n','x',now())""",
                    True,
                ),
                ("""UPDATE auth."user" SET "twoFactorEnabled"=true WHERE id='a'""", True),
                ("""UPDATE auth."user" SET "twoFactorEnabled"=false WHERE id='a'""", False),
                ("""UPDATE auth."user" SET email='changed@example.com' WHERE id='a'""", True),
                ("""UPDATE auth."user" SET email=upper(email),name='New' WHERE id='a'""", False),
            ]:
                with db.transaction(force_rollback=True):
                    if "'other','n'" in change:
                        q("ALTER TABLE auth.account DISABLE TRIGGER company_member")
                    q(change)
                    assert closed() == ("alias/live other" if closes else "/kept live other"), (
                        change
                    )
        # A known browser is revoked with its login, and stays known after one ran out.
        with db.transaction(force_rollback=True):
            q("""INSERT INTO auth.known_browser VALUES('live','a','one',now()+interval '1 day'),
                ('kept','a',NULL,now()+interval '1 day'),('other','b','x',now()+interval '1 day')""")

            def known() -> Any:
                return val(
                    "SELECT string_agg(digest||coalesce(':'||sid,''),' ' ORDER BY digest)"
                    " FROM auth.known_browser"
                )

            for ending, remains in [
                ("""DELETE FROM auth."session" WHERE id='one'""", "kept other:x"),
                (
                    """UPDATE auth."session" SET "expiresAt"=now()-interval '1 minute';
                    DELETE FROM auth."session" WHERE id='one'""",
                    "kept live other:x",
                ),
                (f"SELECT auth.end_sessions('{who}')", "other:x"),
            ]:
                with db.transaction(force_rollback=True):
                    q(ending)
                    assert known() == remains, ending
        q(
            """INSERT INTO auth."user"(id,name,email,"emailVerified") VALUES('pending','Sample',
        'pending@example.com',false)"""
        )
        with db.transaction(force_rollback=True):
            q(
                """INSERT INTO auth."scimUser" VALUES('d','company','company','pending','scoped',
            'pending@example.com','index','pending@example.com','w','e','display','format',NULL,NULL,
            '[]',NULL,NULL,NULL,true,'id',now(),now())"""
            )
            q("""INSERT INTO auth."scimSubject" VALUES ('profile','pending','d',1,now(),now())""")
            check(""""profileSourceId" IS NULL FROM auth."scimSubject" WHERE id='profile' """)
            check("auth.first_company('pending@example.com','office')='pending'")
            for address, provider in [
                ("first@example.com", "office"),
                ("pending@example.com", "other"),
            ]:
                check(f"auth.first_company('{address}','{provider}') IS NULL")
            with db.transaction(force_rollback=True):
                q("""UPDATE auth."user" SET email='after@example.com' WHERE id='pending'""")
                check("auth.first_company('after@example.com','office') IS NULL")
            # Someone who came by company login and never opened the app loses only that.
            with db.transaction(force_rollback=True):
                q("""UPDATE auth."user" SET "twoFactorEnabled"=true WHERE id='pending'""")
                q("""INSERT INTO auth."twoFactor"(id,secret,"backupCodes","userId",verified)
                    VALUES('p','test','test','pending',true)""")
                for method in ["primary", "sso:office", "totp:sso:office"]:
                    q(login.format("pending", method))
                q("""UPDATE auth."scimUser" SET active=false WHERE id='d'""")
                check(
                    """array_agg(method)=ARRAY['primary'] FROM auth."session" WHERE "userId"='pending'"""
                )
            for ending in [
                """UPDATE auth."scimUser" SET active=false WHERE id='d'""",
                """DELETE FROM auth."scimUser" WHERE id='d'""",
            ]:
                with db.transaction(force_rollback=True):
                    q(login.format("pending", "sso:office"))
                    q("UPDATE signin_policy SET provider=NULL")
                    q(ending)
                    check("""exists(SELECT FROM auth."session" WHERE "userId"='pending')""", False)
            # Recreate a stale marker to check eligibility independently of trigger cleanup.
            for update in [
                """UPDATE auth."scimUser" SET active=false WHERE id='d'""",
                """INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt",
                    "updatedAt") VALUES('temp','pending','temporary',now(),'primary',now()+interval '1 hour',now())""",
            ]:
                with db.transaction(force_rollback=True):
                    q(update)
                    q(
                        "INSERT INTO auth.pending_company VALUES('pending','d') ON CONFLICT DO NOTHING"
                    )
                    check("auth.first_company('pending@example.com','office') IS NULL")
            for update in [
                """UPDATE auth."user" SET "emailVerified"=true WHERE id='pending' """,
                """UPDATE auth."user" SET "twoFactorEnabled"=true WHERE id='pending' """,
                """UPDATE accounts SET suspended_at=now()""",
                """INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt") VALUES
            ('local','pending','credential','pending',now())""",
                """INSERT INTO auth.passkey(id,"userId","publicKey","credentialID",counter,
            "deviceType","backedUp") VALUES ('local','pending','test','sample',0,'test',false)""",
                """UPDATE auth."scimUser" SET active=false WHERE id='d'""",
            ]:
                with db.transaction(force_rollback=True):
                    q(update)
                    check("auth.first_company('pending@example.com','office') IS NULL")
            for update in [
                """"userName"='other@example.com' """,
                """"primaryEmail"='other@example.com' """,
                """"serializedEmails"='[{"value":"other@sub.example.com"}]' """,
            ]:
                fails('UPDATE auth."scimUser" SET ' + update)
            with db.transaction(force_rollback=True):
                q(
                    """INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt",
            "updatedAt") VALUES('temp','pending','temporary',now(),'primary',now()+interval '1 hour',now())"""
                )
                q("""DELETE FROM auth."session" WHERE id='temp'""")
                check("auth.first_company('pending@example.com','office') IS NULL")
            q(
                """INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt") VALUES
            ('sso','pending','office','pending',now())"""
            )
            check(""""emailVerified" FROM auth."user" WHERE id='pending' """)
            check("exists(select from auth.pending_company where uid='pending')", False)

        check("auth.fresh('password','one')")
        check(
            """exists(select from pg_locks where pid=pg_backend_pid() and locktype='advisory' and
            objid::bigint=(hashtextextended('a',1) & 4294967295))"""
        )
        fails(
            f"insert into public.signin_links values('other','{who}','c',true,false)",
            psycopg.errors.UniqueViolation,
        )
        fails(
            "insert into public.signin_links values('other',gen_random_uuid(),'a',true,false)",
            psycopg.errors.UniqueViolation,
        )
        with db.transaction(force_rollback=True):
            q(f"select auth.end_sessions('{friend}')")
            check(
                """exists(select from pg_locks where pid=pg_backend_pid() and locktype='advisory' and
            objid::bigint=(hashtextextended('b',1) & 4294967295))"""
            )

        check("auth.fresh('unknown','one')", False)
        check("auth.fresh('delete','missing')", False)
        check("signin_fresh('delete',null,extract(epoch from now())::bigint-1)")
        check("signin_fresh('delete','missing',extract(epoch from now())::bigint-1)", False)
        check("signin_fresh('delete',null,extract(epoch from now())::bigint+10)", False)
        check("signin_fresh('delete',null,extract(epoch from now())::bigint-310)", False)
        for upd in [
            "method='changed'",
            "\"loginAt\"=now()+interval '1 minute'",
            "\"userId\"='b'",
            "id='other'",
        ]:
            fails('UPDATE auth."session" SET ' + upd)

        def stale(edit: str) -> None:
            with db.transaction(force_rollback=True):
                q(edit)
                assert not context(), edit

        assert not context(sid="other")
        assert not context(account=alt)
        assert context()["owner"] and context()["person"] == who
        assert not security()["policy"]["recoveryReady"]
        assert security(",'requireTwoStep',true").get("conflict")
        assert context(",'other',true").get("denied")
        stale("UPDATE signin_links SET revoked=true")
        stale("UPDATE signin_links SET hosted=false")
        stale("UPDATE people SET deleted_at=now()")
        stale("UPDATE accounts SET deleted_at=now()")
        stale("UPDATE people SET age_confirmed_at=null")
        stale("DELETE FROM memberships")
        with db.transaction(force_rollback=True):
            q('UPDATE auth."session" SET "expiresAt"=now()-interval \'1 minute\'')
            check("auth.fresh('delete','one')", False)
            assert not context()
        with db.transaction(force_rollback=True):
            q("UPDATE public.signin_sessions SET login_at=now()-interval '5 minutes'")
            assert context(",'requireTwoStep',true").get("denied")
            check("auth.fresh('disable','one')", False)
        with db.transaction(force_rollback=True):
            q("UPDATE memberships SET role='viewer'")
            q(f"INSERT INTO public.memberships VALUES('{org}','{friend}','owner',now())")
            assert "policy" not in context()
            assert context(",'requireTwoStep',true").get("denied")
            assert security(",'requireTwoStep',true").get("denied")
        check("auth.directory_enabled('company')")
        check("auth.directory_enabled('missing')", False)
        check("auth.provider_enabled('office','example.com')")
        check("auth.provider_enabled('other','example.com')", False)
        check("auth.provider_enabled('office','other.example.com')", False)
        for update in ["plan='other'", "deleted_at=now()", "suspended_at=now()"]:
            with db.transaction(force_rollback=True):
                q("UPDATE public.accounts SET " + update)
                check("auth.directory_enabled('company')", False)
                check("auth.provider_enabled('office','example.com')", False)
                q("UPDATE memberships SET role='viewer'")
                with db.transaction(force_rollback=True):
                    q("select signin_remove('company','a')")
                    check("exists(select from memberships where role='viewer')", False)
                q("UPDATE memberships SET role='owner'")
                if "suspended" in update:
                    assert context(",'requireTwoStep',true").get("denied")
                if "plan" in update:
                    assert (
                        "company" not in context()["policy"]
                        and "directory" not in context()["policy"]
                    )
                    assert context(",'requireCompany',true").get("denied")
        with db.transaction(force_rollback=True):
            q("UPDATE memberships SET role='viewer'")
            fails("select signin_remove('missing','a')", psycopg.errors.NoDataFound)
        with db.transaction(force_rollback=True):
            q("UPDATE signin_policy SET require_company=true")
            assert context().get("missing") == "company_login_required"
            assert context(",'requireCompany',false").get("denied")

            def allowed(
                method: str, role: str = "viewer", address: str = "first@example.com"
            ) -> Any:
                return val(f"select signin_allowed('{org}','{role}','{method}','{address}')")

            assert allowed("sso:office")
            assert not allowed("primary", "owner")
            assert not allowed("passkey")
            assert allowed("passkey", "owner")
            assert not allowed("sso:office", address="first@other.example.com")
            assert not allowed("sso:other")
            check(f"signin_allowed('{org}','viewer','sso:office',null)", False)
            q("UPDATE signin_policy SET require_two=true")
            assert not allowed("sso:office")
            assert allowed("totp:sso:office") and allowed("backup:sso:office")
            q("UPDATE public.accounts SET plan='other'")
            assert not allowed("totp:sso:office")
        q("""INSERT INTO auth.passkey(id,"userId","publicKey","credentialID",counter,"deviceType","backedUp")
     VALUES ('k','a','test','k',0,'test',false),('foreign','b','test','other',0,'test',false)""")
        check("auth.remove_key('a','k')", False)
        check("auth.remove_key('a','foreign')", False)
        assert security(",'requireCompany',true").get("conflict")
        q("UPDATE auth.passkey SET counter=counter WHERE id='k'")
        check("tested FROM auth.passkey WHERE id='k'")
        assert security()["policy"]["recoveryReady"]
        with db.transaction(force_rollback=True):
            q(f"insert into memberships values('{org}','{friend}','owner',now())")
            assert security(",'requireCompany',true").get("conflict")
            q("update signin_links set revoked=true where subject='b'")
            q("update auth.passkey set counter=counter where id='foreign'")
            assert security(",'requireCompany',true").get("conflict")
        with db.transaction(force_rollback=True):
            assert security(",'requireCompany',true")["policy"]["requireCompany"]
            check("require_company from signin_policy")
        q("""INSERT INTO auth.passkey(id,"userId","publicKey","credentialID",counter,"deviceType","backedUp")
     VALUES ('k2','a','test','k2',0,'test',false)""")
        check("auth.remove_key('a','k')", False)
        check("auth.remove_key('a','foreign')", False)
        check("auth.remove_key('a','k2')")
        check("exists(select from signin_recovery where subject='a')")
        with db.transaction(force_rollback=True):
            q("delete from auth.passkey where id='k'")
            check("exists(select from signin_recovery where subject='a')", False)
        with db.transaction(force_rollback=True):
            q("set local role app_runtime")
            check(f"auth.end_sessions('{who}')", 1)
            q("reset role")
            check("exists(select from signin_sessions where subject='a')", False)
            check("revoked from signin_links where subject='alias'")
            check("revoked from signin_links where subject='a'", False)
        for days in [None, 6, 8]:
            with db.transaction(force_rollback=True):
                if days:
                    q(f"UPDATE people SET deleted_at=now()-interval '{days} days'")
                stmt = f"select auth.erase_user('{who}')"
                if days != 8:
                    fails(stmt)
                else:
                    assert val(stmt) == 1
                    check("revoked from signin_links where subject='a'")
                    check("exists(select from signin_sessions where subject='a')", False)
        q(
            """INSERT INTO auth."scimUser" VALUES('scim','company','company','a','c',
            'first@example.com','key','first@example.com','w','e','display','format',NULL,NULL,'[]',
            NULL,NULL,NULL,true,'order',now(),now())"""
        )
        with db.transaction(force_rollback=True):
            q("""UPDATE auth."scimUser" SET active=false""")
            check(f"owner_required FROM accounts WHERE id='{org}'")
            check("exists(SELECT FROM audit_events WHERE action='organization.owner_required')")
        q("""INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt","updatedAt")
          VALUES ('work','a','work',now(),'sso:office',now()+interval '1 hour',now())""")
        q(f"""INSERT INTO public.memberships VALUES('{org}','{friend}','owner',now()),('{alt}','{who}','owner',now());
     INSERT INTO scenes(id,name,created_at,version,phone_owned,keep_improving,owner_id)
            VALUES('{scene}','Example',now(),0,false,false,'{org}');
     INSERT INTO public.place_keys(id,owner_id,issued_by,scene_id,key_hash,label,scopes,created_at,expires_at)
     VALUES(gen_random_uuid(),'{org}','{who}','{scene}','example','test','{{}}',now(),now()+interval '1 day');
     INSERT INTO public.organization_invites VALUES
     (gen_random_uuid(),'{org}','first@example.com','viewer','{friend}','1',now()),
     (gen_random_uuid(),'{org}','other@example.com','viewer','{who}','2',now());
     INSERT INTO public.place_shares(id,scene_id,account_id,email,person_id,role) VALUES
     (gen_random_uuid(),'{scene}','{org}','first@example.com',NULL,'viewer'),
     (gen_random_uuid(),'{scene}','{org}','old@example.com','{who}','viewer')""")
        q("""UPDATE auth."scimUser" SET active=true""")
        check("exists(select from signin_sessions where sid='work')")
        check(f"exists(select from memberships where person_id='{who}' and account_id='{org}')")
        q("""UPDATE auth."scimUser" SET active=false""")
        check("revoked from signin_links where subject='alias'", False)
        check("revoked from signin_links where subject='a'", False)
        check("exists(select from signin_sessions where sid='one')")
        check("exists(select from signin_sessions where sid='work')", False)
        check(f"owner_required FROM accounts WHERE id='{org}'", False)
        for relation in [
            "organization_invites",
            "place_shares",
            "place_keys where revoked_at is null",
            f"memberships where account_id='{org}' and person_id='{who}'",
        ]:
            check("exists(select from " + relation + ")", False)
        for relation in [
            "scenes",
            f"signin_removed where account_id='{org}' and person_id='{who}'",
            f"memberships where account_id='{org}' and person_id='{friend}'",
            f"memberships where account_id='{alt}' and person_id='{who}'",
        ]:
            check("exists(select from " + relation + ")")
        fails(
            """INSERT INTO auth."session"(id,"userId",token,"loginAt",method,"expiresAt","updatedAt")
            VALUES('next','a','next',now(),'sso:office',now()+interval '1 hour',now())"""
        )
        for role, _grant, stmt in grants:
            with db.transaction(force_rollback=True):
                q("set local role " + role)
                fails(stmt, psycopg.errors.InsufficientPrivilege)

    grants: list[tuple[str, str, str]] = []
    for role, table in [
        ("signin_runtime", "public.people"),
        ("signin_runtime", "public.accounts"),
        ("signin_runtime", "public.memberships"),
        ("signin_runtime", "public.signin_links"),
        ("signin_runtime", "public.signin_sessions"),
        ("signin_runtime", "auth.imported"),
        ("app_runtime", 'auth."user"'),
        ("app_runtime", "auth.account"),
        ("app_runtime", 'auth."session"'),
        ("app_runtime", "auth.passkey"),
        ("app_runtime", "auth.jwks"),
        ("app_runtime", 'auth."twoFactor"'),
    ]:
        grants.append((role, "SELECT ON " + table, "SELECT * FROM " + table))
    for role in ["app_runtime", "signin_runtime"]:
        grants.append((role, "CREATE ON SCHEMA auth", "create table auth.forbidden(x int)"))
    for table in ["auth.passkey", 'auth."user"', "auth.jwks"]:
        grants.append(
            ("signin_runtime", "DELETE ON " + table, "delete from " + table + " where false")
        )
    grants.extend(
        [
            (
                "signin_runtime",
                "UPDATE(tested) ON auth.passkey",
                "update auth.passkey set tested=true where false",
            ),
            (
                "signin_runtime",
                'UPDATE("userId") ON auth.passkey',
                "update auth.passkey set \"userId\"='b' where false",
            ),
            (
                "signin_runtime",
                "EXECUTE ON FUNCTION public.signin_remove(text,text)",
                "select public.signin_remove('company','a')",
            ),
            (
                "signin_runtime",
                "EXECUTE ON FUNCTION auth.end_sessions(uuid)",
                "select auth.end_sessions(null)",
            ),
            (
                "app_runtime",
                "EXECUTE ON FUNCTION auth.security_info(text,uuid,text,boolean)",
                "select auth.security_info('one',null)",
            ),
        ]
    )

    with db.transaction(force_rollback=True):
        suite()
    for row in rows:
        if row["path"] == "database":
            statement = row["new"]
        else:
            definition = db.execute(
                "SELECT pg_get_functiondef(to_regproc(%s))", (row["path"],)
            ).fetchone()
            if not definition or not definition[0]:
                raise ValueError(row["id"])
            statement = mutate(row, definition[0])
        with db.transaction(force_rollback=True):
            q(statement)
            try:
                suite()
            except AssertionError:
                sys.stdout.write(f"{row['id']} caught database_authority\n")
            else:
                raise AssertionError(row["id"])
