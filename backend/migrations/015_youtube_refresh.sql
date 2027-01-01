begin;
set local lock_timeout = '5s';

create table public.youtube_items (
  kind       text not null check (kind in ('video', 'channel')),
  item_id    text not null,
  checked_at timestamptz not null,
  primary key (kind, item_id)
);

create table public.youtube_refresh_runs (
  id          uuid primary key default gen_random_uuid(),
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  status      text not null default 'running' check (status in ('running', 'done', 'stopped', 'failed')),
  stop_reason text not null default '',
  counts      jsonb not null default '{}'::jsonb,
  oldest_at   timestamptz
);
create index youtube_refresh_runs_started_idx on public.youtube_refresh_runs (started_at desc);

alter table public.youtube_items        enable row level security;
alter table public.youtube_refresh_runs enable row level security;
revoke all privileges on table public.youtube_items, public.youtube_refresh_runs from anon, authenticated;

commit;
