-- 008_m4_path.sql - the path builder: a new job kind and a place for its output (.
-- Why:
-- 1. `jobs.kind` has a CHECK rule listing the allowed job kinds; the path builder is its own job (owner decision, answer 2),
--      so 'build_path' must be allowed.
-- 2. keeps each concept's own best 3 segments in `path_steps.segments`. Choosing across a module (set cover, follow-ups, educator
--      vetoes) must NOT overwrite those, or running the builder twice would start from its own output. The builder writes its result to
--      `chosen_segments` and stamps `built_at`; `segments` stays the candidate list.
-- Safe to run: no existing row changes (new column defaults to an empty list / null). The old CHECK is replaced by the same list plus
-- 'build_path', in one transaction. Never edit this file after it has run.

begin;

alter table public.jobs drop constraint jobs_kind_check;
alter table public.jobs add constraint jobs_kind_check
  check (kind in ('generate', 'resolve_module', 'regenerate_node', 'build_path'));

alter table public.path_steps add column chosen_segments jsonb not null default '[]'::jsonb;
alter table public.path_steps add column built_at timestamptz;      -- null = the path has not been built for this step yet

commit;
