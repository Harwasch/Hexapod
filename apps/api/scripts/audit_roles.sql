-- Run as the migration owner after 0077. Grant each group to a distinct
-- non-owner login outside this script. The web login gets teloverse_app only.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'teloverse_app') THEN
    CREATE ROLE teloverse_app NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'teloverse_retention') THEN
    CREATE ROLE teloverse_retention NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA public TO teloverse_app, teloverse_retention;
REVOKE ALL ON audit_events FROM teloverse_app, teloverse_retention;
GRANT SELECT, INSERT ON audit_events TO teloverse_app;
GRANT USAGE ON SEQUENCE audit_events_id_seq TO teloverse_app;
GRANT SELECT, DELETE ON audit_events TO teloverse_retention;
GRANT UPDATE (ip, user_agent) ON audit_events TO teloverse_retention;
GRANT INSERT ON public.spent_signins TO teloverse_app;
GRANT EXECUTE ON FUNCTION public.expire_spent_signins() TO teloverse_app;
