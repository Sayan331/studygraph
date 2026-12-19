-- 005_roadmap_outline.sql
-- Why: resuming a failed job needs the architect's outline back exactly as the model wrote it (real module
-- slugs and the one-line concept summaries). Migration 001 stores neither, so 004's resume had to park the
-- summaries in concepts.relates_to_summary. Store the whole validated ConceptOutline
-- (app/schemas/graph.py) as one jsonb document instead, like the profile and the intake.
-- Safe to run: it only adds a column; existing rows get '{}' (= "no outline saved": a retry rebuilds it).

begin;

alter table public.roadmaps
  add column outline jsonb not null default '{}'::jsonb;

comment on column public.roadmaps.outline is
  'Full ConceptOutline (app/schemas/graph.py) as JSON, saved as soon as the architect finishes step 1. ''{}'' = none yet.';

commit;
