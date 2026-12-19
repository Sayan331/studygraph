-- 011_roadmap_is_sample.sql - mark which roadmap is the public, read-only sample.
-- Why: the sample must be viewable without signing in and must never be changed through the API, while every other roadmap stays private.
-- Safe to run: one new column with a default (existing rows become false), then one UPDATE that should say "UPDATE 1".

begin;

alter table public.roadmaps add column is_sample boolean not null default false;

update public.roadmaps set is_sample = true where id = 'b03300fa-df93-4e8b-ae31-86a673012a23';

commit;
