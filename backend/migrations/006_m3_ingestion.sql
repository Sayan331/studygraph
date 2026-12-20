-- 006_m3_ingestion.sql - tables and columns for the resolver (channel scout, transcripts, segment mapper).
-- Why:
--  * api_usage: one global ledger per day and service. YouTube units (10,000/day free) and Supadata credits
--    (100 free in total) are shared by every user, so the backend counts them in one place and stops
--    before the quota is gone. usage_counters (001) is per user and cannot do that.
--  * channels: resolved YouTube channels (handle -> channel id -> uploads playlist), so the 1-unit lookup
--    is paid once, and the curated seed list in config/channels.yaml has a home in the database.
--  * concept_candidates: the scout's result per concept, so a retry of the resolve job skips the scout.
--  * resources.meta_embedding: embedding of a video's title + description + chapter titles, computed once.
--  * resources.raw_segments: the provider's timed transcript segments, kept so a change of chunking costs
-- no transcript credits. Server-side only, never returned by an API endpoint.
-- Safe to run: it only adds tables and columns; existing rows and policies do not change.

begin;

create table public.api_usage (
  day      date not null default current_date,
  service  text not null check (service in ('youtube_units', 'supadata_credits')),
  amount   int  not null default 0 check (amount >= 0),
  primary key (day, service)
);

create table public.channels (
  channel_id           text primary key,                -- 'UC...'
  handle               text unique,                     -- '@LangChain' (null if unknown)
  title                text not null,
  uploads_playlist_id  text,
  domains              text[] not null default '{}',    -- seed-list tags, e.g. {ai-ml,rag}
  fetched_at           timestamptz not null default now()
);

create table public.concept_candidates (
  roadmap_id   uuid not null references public.roadmaps(id)  on delete cascade,
  concept_id   uuid not null references public.concepts(id)  on delete cascade,
  resource_id  uuid not null references public.resources(id) on delete cascade,
  score        real  not null,
  signals      jsonb not null default '{}'::jsonb,       -- named ranking signals
  primary key (concept_id, resource_id)
);
create index concept_candidates_roadmap_idx on public.concept_candidates (roadmap_id);

alter table public.resources
  add column meta_embedding extensions.vector(384),
  add column raw_segments   jsonb;

comment on column public.resources.raw_segments is
  'Provider transcript segments [{text, offset_ms, duration_ms}]. Server-side only (D43).';

-- Row Level Security: locked like every other table (001). Only concept_candidates is readable by its owner.
alter table public.api_usage          enable row level security;
alter table public.channels           enable row level security;
alter table public.concept_candidates enable row level security;

create policy "read own concept candidates" on public.concept_candidates
  for select to authenticated using (
    exists (select 1 from public.roadmaps r
            where r.id = concept_candidates.roadmap_id and r.user_id = (select auth.uid())));

-- api_usage and channels: deliberately no policies (backend only).

commit;
