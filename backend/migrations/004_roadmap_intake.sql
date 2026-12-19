-- 004_roadmap_intake.sql
-- Why: a failed or timed-out job can be retried (POST /jobs/{id}/retry). The retry must know what the
-- learner originally asked for (goal, target role, background, weekly hours, deadline...), which the
-- roadmaps table did not keep (only title, topics and channels). Store the whole validated Intake
-- (app/schemas/profile.py) as one jsonb document, like the profile.
-- Safe to run: it only adds a column; existing rows get '{}' (= "intake not saved", so they cannot be retried).

begin;

alter table public.roadmaps
  add column intake jsonb not null default '{}'::jsonb;

comment on column public.roadmaps.intake is
  'Full Intake (app/schemas/profile.py) as JSON. ''{}'' = roadmap created before migration 004.';

commit;
