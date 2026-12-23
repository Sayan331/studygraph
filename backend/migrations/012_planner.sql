-- 012_planner.sql - storage for the longer planner: a shared field-map cache and three optional columns.
-- Why:
-- 1. `field_maps` caches, per topic, the list of topics that published sources cover (topic names, source titles and links only, never page text).
-- 2. `roadmaps.plan`, `concepts.practice` and `path_steps.time_parts` hold what the longer planner will write: depth and stages, practice items,
--    and the parts of a study-time figure. Nothing reads or writes them yet.
-- Access: `field_maps` has row level security ON and NO policy, and the browser roles get no privilege. Only the backend's own role reads it.
-- Safe: no existing row changes; the new columns have defaults, so the running code keeps working. One transaction.
-- To undo (loses only what was saved in these places):
--   begin;
--   drop table public.field_maps;
--   alter table public.roadmaps drop column plan;
--   alter table public.concepts drop column practice;
--   alter table public.path_steps drop column time_parts;
--   commit;
-- Never edit this file after it has run.

begin;
set local lock_timeout = '5s';   -- give up rather than make the live site wait behind a busy table

create table public.field_maps (
  topic_key  text primary key check (char_length(topic_key) between 1 and 200),
  map        jsonb not null check (jsonb_typeof(map) = 'object'),
  created_at timestamptz not null default now()
);
alter table public.field_maps enable row level security;
revoke all privileges on table public.field_maps from anon, authenticated;

alter table public.roadmaps   add column plan       jsonb not null default '{}'::jsonb;
alter table public.concepts   add column practice   jsonb not null default '[]'::jsonb;
alter table public.path_steps add column time_parts jsonb not null default '{}'::jsonb;

commit;
