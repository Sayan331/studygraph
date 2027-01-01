-- 015_youtube_refresh.sql - storage for the refresh of data that came from the YouTube Data API.
-- Why:
-- 1. `youtube_items` says when YouTube last answered about each video and channel. No existing column says that (`resources.fetched_at` is the
--    time of the transcript), and videos that exist only inside saved roadmaps have no row of their own anywhere.
-- 2. `youtube_refresh_runs` is the log of every run; /health reads the last successful one and the age of the oldest stored item.
-- Access: both tables have row level security ON and NO policy, and the browser roles get no privilege. Only the backend's own role reads them.
-- Safe: no existing table or row changes. One transaction.
-- To undo (the refresh stops working; nothing else uses these tables):
--   begin;
--   drop table public.youtube_items, public.youtube_refresh_runs;
--   commit;
-- Never edit this file after it has run.

begin;
set local lock_timeout = '5s';   -- give up rather than make the live site wait behind a busy table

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
  oldest_at   timestamptz                      -- the oldest stored item when the run ended
);
create index youtube_refresh_runs_started_idx on public.youtube_refresh_runs (started_at desc);

alter table public.youtube_items        enable row level security;
alter table public.youtube_refresh_runs enable row level security;
revoke all privileges on table public.youtube_items, public.youtube_refresh_runs from anon, authenticated;

commit;
