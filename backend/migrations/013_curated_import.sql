-- 013_curated_import.sql - storage for hand-written (curated) roadmaps that are imported from a file.
-- Why:
-- 1. `roadmaps.origin` tells a curated roadmap from a generated one: agents and edits are refused on a curated one.
-- 2. `modules.slug` and `concepts` are matched by the ids in the file, so importing again updates the same rows and ticks are kept.
--    `modules.stage_slug` says which stage of the file a module belongs to (the stages themselves are in `roadmaps.plan`, added by 012).
-- 3. `concepts.priority`, `interview_first`, `rank` hold the file's marks. `removed_at` HIDES a concept that a later file no longer names:
--    it is never deleted, because deleting it would delete everyone's ticks.
-- 4. `roadmap_versions` keeps the last imported files, so an import can be undone.
-- Access: `roadmap_versions` has row level security ON and NO policy, and the browser roles get no privilege. Only the backend's own role reads it.
-- Safe: no existing row changes (existing roadmaps become 'generated', the rest is empty). One transaction.
-- To undo (first put back the code from before this migration; it loses the saved files and marks, and concepts hidden by an import show again,
-- so do it only while no curated roadmap has been imported):
--   begin;
--   set local lock_timeout = '5s';
--   drop table public.roadmap_versions;
--   alter table public.concepts drop column priority, drop column interview_first, drop column rank, drop column removed_at;
--   alter table public.modules  drop column slug, drop column stage_slug;          -- this also drops modules_slug_idx
--   alter table public.roadmaps drop column origin;
--   commit;
-- Never edit this file after it has run.

begin;
set local lock_timeout = '5s';   -- give up rather than make the live site wait behind a busy table

alter table public.roadmaps add column origin text not null default 'generated' check (origin in ('generated', 'curated'));

alter table public.modules add column slug text, add column stage_slug text;
create unique index modules_slug_idx on public.modules (roadmap_id, slug) where slug is not null;

alter table public.concepts
  add column priority        text check (priority in ('must', 'good', 'optional')),
  add column interview_first boolean not null default false,
  add column rank            int check (rank >= 1),
  add column removed_at      timestamptz;

create table public.roadmap_versions (
  roadmap_id uuid not null references public.roadmaps(id) on delete cascade,
  version    int not null,
  file       jsonb not null,
  created_at timestamptz not null default now(),
  primary key (roadmap_id, version)
);
alter table public.roadmap_versions enable row level security;
revoke all privileges on table public.roadmap_versions from anon, authenticated;

commit;
