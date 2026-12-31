-- Run as the application schema administrator after Alembic 0078. The three
-- roles must already exist, with no inherited privileges or role memberships.
-- The auth schema belongs to signin_migrator.
REVOKE ALL ON SCHEMA auth FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER ROLE signin_runtime SET search_path = auth;
ALTER ROLE signin_migrator SET search_path = auth;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.signin_sessions TO signin_migrator;
GRANT EXECUTE ON FUNCTION public.signin_context(text,uuid,text,boolean),
  public.signin_directory_scope(text,text),public.signin_members(uuid),
  public.signin_directory(text), public.signin_remove(text,text),
  public.signin_provider(text,text),public.signin_owners(uuid),public.signin_subject(uuid,boolean),public.signin_due(),
  public.signin_company(text,text),public.signin_retire(text),
  public.signin_return(text,text) TO signin_migrator;
GRANT SELECT, INSERT ON public.signin_links TO app_runtime;
GRANT SELECT ON public.signin_sessions, public.signin_policy, public.signin_removed TO app_runtime;
GRANT DELETE ON public.signin_removed TO app_runtime;
GRANT SELECT ON public.signin_recovery TO app_runtime;
GRANT INSERT, DELETE ON public.signin_recovery TO signin_migrator;
GRANT SELECT ON public.signin_recovery TO signin_migrator;
