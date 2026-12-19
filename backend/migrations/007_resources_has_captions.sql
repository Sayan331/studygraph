-- 007_resources_has_captions.sql - remember whether a video has captions.
-- Why: the scout needs "captions exist" (YouTube contentDetails.caption) to know a transcript can be fetched. Without a
-- column the catalogue had to be re-listed from YouTube on every resolve (~36-84 units). With it, the catalogue is read from
-- `resources` while the channel's `channels.fetched_at` is younger than limits.yaml youtube.channel_refresh_days.
-- Safe to run: adds one column; existing rows get false (only rows saved by a catalogue run are ever read as catalogue,
-- and those are re-listed once because their channel has no fresh fetched_at).

begin;

alter table public.resources add column has_captions boolean not null default false;

commit;
