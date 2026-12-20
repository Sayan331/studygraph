-- 003_learner_profile_json.sql
-- Why: the profiler's LearnerProfile has more fields than learner_profiles has columns
-- (target_depth, deadline_days, feasibility, feasibility_note, assumptions, total_hours...).
-- Instead of one column per field, store the whole validated profile as one jsonb document.
-- The old columns from 001 stay (migrations are never edited); the backend
-- will simply not use them, and the new column is the source of truth.
-- Safe to run: it only adds a column; no existing data or policies change.

begin;

alter table public.learner_profiles
  add column profile jsonb not null default '{}'::jsonb;

comment on column public.learner_profiles.profile is
  'Full LearnerProfile (app/schemas/profile.py) as JSON. Source of truth; older columns are unused.';

commit;
