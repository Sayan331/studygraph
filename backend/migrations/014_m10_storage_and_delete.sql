-- 014_m10_storage_and_delete.sql - storage for roadmaps built from a goal, a resume and projects, and for deleting a roadmap's content.
-- Why:
-- 1. `roadmaps.analysis` will hold the subjects found for a learner. `roadmaps.erased_at` marks a roadmap whose content was deleted: the row stays,
--    with its dates, because the daily limits are counted from roadmap and job rows.
-- 2. `roadmap_stages` (one row per subject), `projects`, `project_questions` and `concepts.seen_in` (where a project uses a topic) are new storage.
--    Nothing reads or writes them yet. No table holds whole files.
-- 3. `jobs.kind` gets four new job kinds, and `roadmaps.origin` the value 'project': the container of a project added on its own. The daily
--    roadmap limit and "My roadmaps" must tell it from a roadmap, also after its content was deleted.
-- 4. Guards in the database itself: a deleted roadmap stays empty (a job that was still running cannot write into it), and a public or curated
--    roadmap can never be marked deleted.
-- Access: the three new tables have row level security ON and NO policy, and the browser roles get no privilege.
-- Safe: no existing row changes (new columns have defaults). One transaction: everything happens or nothing does.
--    It refuses to run if a stored roadmap has an empty title, because an empty title will now mean "content deleted".
-- To undo (put back the code from before this migration first; content that was deleted does not come back, and a deleted roadmap would then show
-- as a blank card). The four new job kinds are left allowed: job rows are never deleted, and older code is not affected by them.
--   begin;
--   set local lock_timeout = '5s';
--   drop function public.refuse_write_to_erased() cascade;                  -- also drops its triggers
--   drop function public.freeze_erased_roadmap() cascade;
--   drop function public.guard_job_of_erased() cascade;
--   drop table public.project_questions, public.projects, public.roadmap_stages;
--   alter table public.concepts drop column seen_in;
--   alter table public.roadmaps drop constraint roadmaps_erased_is_empty, drop constraint roadmaps_public_never_erased;
--   alter table public.roadmaps drop column analysis, drop column erased_at;
--   update public.roadmaps set origin = 'generated' where origin = 'project';     -- they stay, as roadmaps with no modules
--   alter table public.roadmaps drop constraint roadmaps_origin_check;
--   alter table public.roadmaps add constraint roadmaps_origin_check check (origin in ('generated', 'curated'));
--   commit;
-- Never edit this file after it has run.

begin;
set local lock_timeout = '5s';   -- give up rather than make the live site wait behind a busy table

-- ============ A roadmap ============
alter table public.roadmaps
  add column analysis  jsonb not null default '{}'::jsonb,
  add column erased_at timestamptz;

-- "Deleted" and "has no title" mean the same thing, so the app can tell them apart by the title alone; and a deleted row holds no content.
alter table public.roadmaps add constraint roadmaps_erased_is_empty check (
  (erased_at is null) = (title <> '')
  and (erased_at is null or (topics = '{}' and preferred_channels = '{}' and intake = '{}'::jsonb and outline = '{}'::jsonb
                             and plan = '{}'::jsonb and review = '{}'::jsonb and analysis = '{}'::jsonb)));
-- The public sample and curated roadmaps cannot be deleted, not even by their owner or by a mistake in the code.
alter table public.roadmaps add constraint roadmaps_public_never_erased check (erased_at is null or (not is_sample and origin <> 'curated'));

alter table public.roadmaps drop constraint roadmaps_origin_check;
alter table public.roadmaps add constraint roadmaps_origin_check check (origin in ('generated', 'curated', 'project'));

alter table public.concepts add column seen_in jsonb not null default '[]'::jsonb;

-- ============ New tables ============
create table public.roadmap_stages (
  id         uuid primary key default gen_random_uuid(),
  roadmap_id uuid not null references public.roadmaps(id) on delete cascade,
  slug       text not null,                        -- modules.stage_slug points at it
  title      text not null,
  position   int not null,
  level      text check (level in ('none', 'beginner', 'intermediate', 'advanced')),
  reason     text not null default '',             -- why this subject is in the roadmap
  state      text not null default 'waiting' check (state in ('waiting', 'planning', 'ready', 'paused', 'failed')),
  plan       jsonb not null default '{}'::jsonb,   -- the planner's saved answers for this subject
  basic      boolean not null default false,       -- planned by the lighter model
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (roadmap_id, slug),
  unique (roadmap_id, position) deferrable initially deferred   -- checked at commit, so stages can be re-ordered
);

create table public.projects (
  id         uuid primary key default gen_random_uuid(),
  roadmap_id uuid not null references public.roadmaps(id) on delete cascade,
  user_id    uuid not null references auth.users(id) on delete cascade,
  kind       text not null check (kind in ('repo', 'description')),
  name       text not null,
  repo_url   text,
  commit_sha text,
  my_part    text not null default '',
  answers    jsonb not null default '{}'::jsonb,   -- the five answers about a project described in words
  findings   jsonb not null default '{}'::jsonb,   -- what it uses and decided, with file, lines and a short quote
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (id, roadmap_id)                          -- lets a question prove it belongs to the same roadmap as its project
);
create index projects_roadmap_idx on public.projects (roadmap_id);
create index projects_user_idx on public.projects (user_id);

create table public.project_questions (
  id         uuid primary key default gen_random_uuid(),
  roadmap_id uuid not null,
  project_id uuid not null,
  chain      text not null,
  position   int not null,
  question   text not null,
  answer     text not null,
  checks     text not null default '',             -- what the interviewer checks
  mistake    text not null default '',             -- a common mistake
  label      text check (label in ('repo_says', 'seen_in_code', 'no_reason')),
  links      jsonb not null default '[]'::jsonb,
  my_reason  text not null default '',             -- "my real reason was ..."
  feedback   text check (feedback in ('matches', 'does_not_match')),
  created_at timestamptz not null default now(),
  foreign key (project_id, roadmap_id) references public.projects (id, roadmap_id) on delete cascade,
  unique (project_id, chain, position)
);
create index project_questions_roadmap_idx on public.project_questions (roadmap_id);

create trigger roadmap_stages_updated before update on public.roadmap_stages for each row execute function public.set_updated_at();
create trigger projects_updated       before update on public.projects       for each row execute function public.set_updated_at();

alter table public.roadmap_stages    enable row level security;
alter table public.projects          enable row level security;
alter table public.project_questions enable row level security;
revoke all privileges on table public.roadmap_stages, public.projects, public.project_questions from anon, authenticated;

-- ============ Job kinds ============
alter table public.jobs drop constraint jobs_kind_check;
alter table public.jobs add constraint jobs_kind_check
  check (kind in ('generate', 'resolve_module', 'regenerate_node', 'build_path', 'run_roadmap', 'fill_gaps',
                  'analyse', 'build_stages', 'write_notes', 'project_questions'));

-- ============ A deleted roadmap stays empty ============
-- `for key share` is the lock a foreign key already takes. Deleting locks the roadmap row `for update`, so a write that arrives during a delete
-- waits for it to finish, then sees `erased_at` and is refused.
create function public.refuse_write_to_erased() returns trigger language plpgsql set search_path = '' as $$
declare gone timestamptz;
begin
  select r.erased_at into gone from public.roadmaps r where r.id = new.roadmap_id for key share;
  if gone is not null then
    raise exception 'this roadmap''s content was deleted' using errcode = 'check_violation';
  end if;
  return new;
end;
$$;

create trigger keep_erased_empty before insert or update on public.modules            for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.concepts           for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.concept_edges      for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.path_steps         for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.concept_candidates for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.learner_profiles   for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.progress           for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.roadmap_versions   for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.roadmap_stages     for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.projects           for each row execute function public.refuse_write_to_erased();
create trigger keep_erased_empty before insert or update on public.project_questions  for each row execute function public.refuse_write_to_erased();

-- The emptied roadmap row itself cannot be changed again (a late job cannot put a title, a plan or a status back).
create function public.freeze_erased_roadmap() returns trigger language plpgsql set search_path = '' as $$
begin
  raise exception 'this roadmap''s content was deleted' using errcode = 'check_violation';
end;
$$;
create trigger keep_erased_empty before update on public.roadmaps for each row when (old.erased_at is not null)
  execute function public.freeze_erased_roadmap();

-- Its job rows: no new job, and a late one may still record what it spent (the limits need that) but no words.
create function public.guard_job_of_erased() returns trigger language plpgsql set search_path = '' as $$
declare gone timestamptz;
begin
  select r.erased_at into gone from public.roadmaps r where r.id = new.roadmap_id for key share;
  if gone is null then
    return new;
  end if;
  if tg_op = 'INSERT' then
    raise exception 'this roadmap''s content was deleted' using errcode = 'check_violation';
  end if;
  new.stage := null;
  new.error := case when new.error is null then null else coalesce(substring(new.error from '^([a-z_]+): '), 'other') || ': removed' end;
  new.counts := coalesce((select jsonb_object_agg(e.key, e.value) from jsonb_each(new.counts) as e where jsonb_typeof(e.value) = 'number'), '{}'::jsonb);
  return new;
end;
$$;
create trigger keep_erased_empty before insert or update on public.jobs for each row execute function public.guard_job_of_erased();

revoke execute on function public.refuse_write_to_erased(), public.freeze_erased_roadmap(), public.guard_job_of_erased()
  from public, anon, authenticated;

commit;
