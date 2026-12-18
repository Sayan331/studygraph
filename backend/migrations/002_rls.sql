-- 002_rls.sql - Row Level Security policies.
-- Why: 001 enabled RLS on every table with no policies (fully locked).
-- Rule here: signed-in users may READ their own rows; ALL writes go through the backend,
-- which connects as the table owner and is not restricted by RLS.
-- (select auth.uid()) is wrapped in a sub-select so Postgres evaluates it once per query, not per row.

begin;

-- ===== Tables with a user_id column: read own rows =====
create policy "read own profile" on public.profiles
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "read own usage" on public.usage_counters
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "read own roadmaps" on public.roadmaps
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "read own learner profiles" on public.learner_profiles
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "read own progress" on public.progress
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "read own jobs" on public.jobs
  for select to authenticated using ((select auth.uid()) = user_id);

-- ===== Roadmap parts: readable if the parent roadmap is yours =====
create policy "read own modules" on public.modules
  for select to authenticated using (
    exists (select 1 from public.roadmaps r
            where r.id = modules.roadmap_id and r.user_id = (select auth.uid())));

create policy "read own concepts" on public.concepts
  for select to authenticated using (
    exists (select 1 from public.roadmaps r
            where r.id = concepts.roadmap_id and r.user_id = (select auth.uid())));

create policy "read own concept edges" on public.concept_edges
  for select to authenticated using (
    exists (select 1 from public.roadmaps r
            where r.id = concept_edges.roadmap_id and r.user_id = (select auth.uid())));

create policy "read own path steps" on public.path_steps
  for select to authenticated using (
    exists (select 1 from public.roadmaps r
            where r.id = path_steps.roadmap_id and r.user_id = (select auth.uid())));

-- ===== Shared, non-personal data: any signed-in user may read =====
create policy "signed-in users read resources" on public.resources
  for select to authenticated using (true);

create policy "signed-in users read market snapshots" on public.market_snapshots
  for select to authenticated using (true);

-- transcript_chunks and segment_judgements: deliberately no policies (backend only).

commit;