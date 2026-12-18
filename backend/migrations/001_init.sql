-- 001_init.sql - creates every StudyGraph table.
-- Why: one numbered file that rebuilds the whole schema anywhere, in order.
-- Run once in the Supabase SQL editor. Security policies come in 002_rls.sql.

begin;

-- pgvector lives in Supabase's "extensions" schema; this is a no-op if already enabled.
create extension if not exists vector with schema extensions;

-- Small helper: keeps updated_at current whenever a row changes.
create or replace function public.set_updated_at() returns trigger
language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- ============ Users ============

-- App settings per user. auth.users is Supabase's own login table.
create table public.profiles (
  user_id          uuid primary key references auth.users(id) on delete cascade,
  display_name     text,
  default_provider text not null default 'gemini',
  model_overrides  jsonb not null default '{}'::jsonb,   -- e.g. {"architect": "some-model"}
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);

-- Fair-use budgets for shared resources, one row per user per day.
create table public.usage_counters (
  user_id         uuid not null references auth.users(id) on delete cascade,
  day             date not null default current_date,
  transcripts     int not null default 0,
  searches        int not null default 0,
  llm_tokens_in   bigint not null default 0,
  llm_tokens_out  bigint not null default 0,
  primary key (user_id, day)
);

-- ============ A roadmap ============

create table public.roadmaps (
  id                 uuid primary key default gen_random_uuid(),
  user_id            uuid not null references auth.users(id) on delete cascade,
  title              text not null,
  topics             text[] not null,
  status             text not null default 'draft'
                     check (status in ('draft', 'planning', 'resolving', 'ready', 'failed')),
  preferred_channels text[] not null default '{}',
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index roadmaps_user_idx on public.roadmaps (user_id, created_at desc);

-- What the learner profiler decided, one per roadmap.
create table public.learner_profiles (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references auth.users(id) on delete cascade,
  roadmap_id      uuid not null unique references public.roadmaps(id) on delete cascade,
  levels          jsonb not null default '{}'::jsonb,     -- start level per domain
  known_concepts  text[] not null default '{}',
  weekly_minutes  int check (weekly_minutes > 0),
  target          text not null default 'placement',
  created_at      timestamptz not null default now()
);

create table public.modules (
  id          uuid primary key default gen_random_uuid(),
  roadmap_id  uuid not null references public.roadmaps(id) on delete cascade,
  title       text not null,
  position    int not null,                 -- display order
  resolved    boolean not null default false, -- resources found yet? (lazy resolution)
  unique (roadmap_id, position)
);

-- The nodes of the knowledge graph.
create table public.concepts (
  id                  uuid primary key default gen_random_uuid(),
  roadmap_id          uuid not null references public.roadmaps(id) on delete cascade,
  module_id           uuid not null references public.modules(id) on delete cascade,
  slug                text not null,          -- e.g. 'rag.chunking'
  title               text not null,
  level               text not null check (level in ('foundation', 'core', 'advanced')),
  description         text not null default '',
  why_it_matters      text not null default '',
  relates_to_summary  text not null default '',
  key_terms           text[] not null default '{}',
  interview_questions jsonb not null default '[]'::jsonb,
  est_minutes         int,
  market_weight       real not null default 0.5 check (market_weight between 0 and 1),
  embedding           extensions.vector(384),
  unique (roadmap_id, slug)
);

-- The edges of the knowledge graph.
create table public.concept_edges (
  roadmap_id  uuid not null references public.roadmaps(id) on delete cascade,
  source_id   uuid not null references public.concepts(id) on delete cascade,
  target_id   uuid not null references public.concepts(id) on delete cascade,
  kind        text not null check (kind in ('prerequisite', 'uses', 'part_of', 'alternative_to')),
  primary key (source_id, target_id, kind),
  check (source_id <> target_id)            -- a concept can't point at itself
);
create index concept_edges_roadmap_idx on public.concept_edges (roadmap_id);

-- The ordered study path.
create table public.path_steps (
  id          uuid primary key default gen_random_uuid(),
  roadmap_id  uuid not null references public.roadmaps(id) on delete cascade,
  position    int not null,
  concept_id  uuid not null references public.concepts(id) on delete cascade,
  segments    jsonb not null default '[]'::jsonb,
  gap         boolean not null default false,
  why_next    text not null default '',
  unique (roadmap_id, position)
);

-- ============ Learning ============

create table public.progress (
  user_id     uuid not null references auth.users(id) on delete cascade,
  roadmap_id  uuid not null references public.roadmaps(id) on delete cascade,
  concept_id  uuid not null references public.concepts(id) on delete cascade,
  segment_ref text not null default '',     -- '' = the whole concept
  status      text not null default 'not_started'
              check (status in ('not_started', 'in_progress', 'done')),
  updated_at  timestamptz not null default now(),
  primary key (user_id, concept_id, segment_ref)
);
create index progress_roadmap_idx on public.progress (user_id, roadmap_id);

-- ============ Shared cache (backend writes only) ============

-- Videos and articles, shared by all users.
create table public.resources (
  id                uuid primary key default gen_random_uuid(),
  kind              text not null check (kind in ('video', 'article')),
  url               text not null unique,
  youtube_id        text unique,
  title             text not null,
  channel_id        text,
  channel_title     text,
  duration_s        int,
  description       text,
  chapters          jsonb not null default '[]'::jsonb,
  has_transcript    boolean not null default false,
  transcript_source text,                   -- 'supadata', 'local', 'chapters'
  fetched_at        timestamptz,
  created_at        timestamptz not null default now()
);
create index resources_channel_idx on public.resources (channel_id);

-- ~1-minute transcript pieces with their meaning as a vector.
create table public.transcript_chunks (
  id          bigint generated always as identity primary key,
  resource_id uuid not null references public.resources(id) on delete cascade,
  start_s     real not null,
  end_s       real not null check (end_s > start_s),
  text        text not null,
  embedding   extensions.vector(384) not null
);
create index transcript_chunks_resource_idx on public.transcript_chunks (resource_id, start_s);
-- HNSW = fast approximate nearest-neighbour search by cosine similarity.
create index transcript_chunks_embedding_idx
  on public.transcript_chunks using hnsw (embedding extensions.vector_cosine_ops);

-- Cached LLM verdicts: "how well does this chunk teach this concept?"
create table public.segment_judgements (
  concept_key text not null,                -- normalised concept, shared across roadmaps
  chunk_id    bigint not null references public.transcript_chunks(id) on delete cascade,
  coverage    smallint not null check (coverage between 0 and 3),
  depth       text not null check (depth in ('intro', 'working', 'interview')),
  clarity     smallint not null check (clarity between 1 and 3),
  evidence    text not null default '',
  model       text not null,
  created_at  timestamptz not null default now(),
  primary key (concept_key, chunk_id)
);

-- Weekly market analysis per domain, shared by all users.
create table public.market_snapshots (
  id         uuid primary key default gen_random_uuid(),
  domain     text not null,
  region     text not null default 'india+remote',
  weights    jsonb not null,
  sources    jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now()
);
create index market_snapshots_lookup_idx on public.market_snapshots (domain, region, created_at desc);

-- ============ Background work ============

create table public.jobs (
  id          uuid primary key default gen_random_uuid(),
  roadmap_id  uuid not null references public.roadmaps(id) on delete cascade,
  user_id     uuid not null references auth.users(id) on delete cascade,
  kind        text not null check (kind in ('generate', 'resolve_module', 'regenerate_node')),
  status      text not null default 'queued'
              check (status in ('queued', 'running', 'needs_key', 'done', 'failed')),
  stage       text,                         -- e.g. 'segment_mapper'
  counts      jsonb not null default '{}'::jsonb,
  error       text,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index jobs_roadmap_idx on public.jobs (roadmap_id, created_at desc);

-- ============ updated_at triggers ============
create trigger profiles_updated  before update on public.profiles  for each row execute function public.set_updated_at();
create trigger roadmaps_updated  before update on public.roadmaps  for each row execute function public.set_updated_at();
create trigger progress_updated  before update on public.progress  for each row execute function public.set_updated_at();
create trigger jobs_updated      before update on public.jobs      for each row execute function public.set_updated_at();

-- ============ Lock every table now ============
-- Row Level Security ON with no policies = nobody can read or write through Supabase's
-- public API until 002_rls.sql adds the rules. Our backend connects as the table owner,
-- which RLS does not restrict, so the backend keeps working.
alter table public.profiles           enable row level security;
alter table public.usage_counters     enable row level security;
alter table public.roadmaps           enable row level security;
alter table public.learner_profiles   enable row level security;
alter table public.modules            enable row level security;
alter table public.concepts           enable row level security;
alter table public.concept_edges      enable row level security;
alter table public.path_steps         enable row level security;
alter table public.progress           enable row level security;
alter table public.resources          enable row level security;
alter table public.transcript_chunks  enable row level security;
alter table public.segment_judgements enable row level security;
alter table public.market_snapshots   enable row level security;
alter table public.jobs               enable row level security;

commit;