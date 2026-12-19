-- 010_lock_down_grants.sql - take away every table privilege from the browser-facing roles.
-- Why: StudyGraph's browser never talks to Postgres directly; every read and write goes through the FastAPI backend, which connects as the
--   table owner. So `anon` (not signed in) and `authenticated` (signed in) need NO privileges on our tables. Today they still hold
--   REFERENCES, TRIGGER and TRUNCATE on all 17 tables, inherited from Supabase's default privileges for new tables.
-- Also closes the door for FUTURE tables (default privileges) and for the one function in `public`.
-- RLS stays on and the "read own ..." policies stay as a second lock: if a SELECT grant is ever added by mistake, RLS still limits rows.
-- Scope: the `public` schema only. Nothing in `auth`, `storage`, `extensions` or any other Supabase schema is touched.
-- Safe: the backend uses the owner role (postgres), which is not touched. `service_role` (Supabase's admin role) is not touched either.

begin;

-- 1. Everything that exists today.
revoke all privileges on all tables    in schema public from anon, authenticated;
revoke all privileges on all sequences in schema public from anon, authenticated;
revoke execute on all functions in schema public from public, anon, authenticated;

-- 2. Everything the postgres role creates from now on (our migrations run as postgres).
alter default privileges for role postgres in schema public revoke all privileges on tables    from anon, authenticated;
alter default privileges for role postgres in schema public revoke all privileges on sequences from anon, authenticated;
alter default privileges for role postgres in schema public revoke execute on functions        from public, anon, authenticated;

commit;
