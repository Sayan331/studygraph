-- 009_m5_orchestration.sql -: search quotas in the ledger, new job kinds, a place for the reviewer's result (DRAFT: not applied).
-- Why:
-- 1. `api_usage.service` has a CHECK rule listing the counted services. counts two more: 'youtube_searches' (global cap 30 a day, owner
--      decision) and 'web_searches' (Tavily/Serper queries, monthly cap). Without this, the first search would fail on insert.
-- 2. `jobs.kind` has a CHECK rule listing the job kinds. adds 'run_roadmap' (the whole orchestrated run: one POST builds everything)
--      and 'fill_gaps' (the gap filler for one module or one concept).
--   3. `roadmaps.review` holds the reviewer's result: issues per round, what was routed to the gap filler, and the "known gaps" left over.
-- Safe to run: no existing row changes. Both CHECK rules are replaced by the old list plus the new names, in one transaction.
-- Never edit this file after it has run.

begin;

alter table public.api_usage drop constraint api_usage_service_check;
alter table public.api_usage add constraint api_usage_service_check
  check (service in ('youtube_units', 'supadata_credits', 'youtube_searches', 'web_searches'));

alter table public.jobs drop constraint jobs_kind_check;
alter table public.jobs add constraint jobs_kind_check
  check (kind in ('generate', 'resolve_module', 'regenerate_node', 'build_path', 'run_roadmap', 'fill_gaps'));

alter table public.roadmaps add column review jsonb not null default '{}'::jsonb;

commit;
