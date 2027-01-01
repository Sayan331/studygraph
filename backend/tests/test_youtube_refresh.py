import asyncio
import json
from datetime import date, timedelta
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import youtube_status
from app.algorithms import core_check
from app.algorithms import yt_refresh as rules
from app.db import core_repo, curated_repo, curated_view_repo, path_repo, repo
from app.db import youtube_refresh_repo as store
from app.db import erase_repo
from app.ingestion.ledger import BudgetExceeded, MemoryLedger
from app.ingestion.youtube import YouTubeClient, YouTubeError
from app.pipeline import youtube_refresh
from app.schemas.cores import PublishedCore
from app.settings import get_settings
from scripts import refresh_youtube
from tests import fakes_cores, fakes_curated
from tests.localdb import pg_bin, throwaway_cluster

REAL_HEALTH_READ = youtube_status._read
pytestmark = pytest.mark.skipif(pg_bin() is None, reason="needs a local PostgreSQL (set PG_BIN)")

OLDER = timedelta(days=13)
USER = "00000000-0000-0000-0000-0000000000aa"
KEPT, DELETED, PRIVATE, UNLISTED, CHAPTERS = "vidKEPT0001", "vidGONE0002", "vidPRIV0003", "vidUNLI0004", "vidCHAP0005"
CURATED = [fakes_curated.video_id(n) for n in (1, 2)]
CORE = fakes_cores.VIDEO
ALL_VIDEOS = [KEPT, DELETED, PRIVATE, UNLISTED, CHAPTERS, *CURATED, CORE]
NOTE = {"kind": "note", "title": "In short", "url": "", "domain": "", "section": "", "summary": "My note.", "source": "prepared"}


def item(video_id: str, title: str = "", *, privacy: str = "public", seconds: int = 900, description: str = "") -> dict:
    return {"id": video_id, "status": {"privacyStatus": privacy, "uploadStatus": "processed"},
            "contentDetails": {"duration": f"PT{seconds}S", "caption": "true"},
            "snippet": {"title": title or f"New title {video_id}", "channelId": "UCkeep", "channelTitle": "New channel name",
                        "description": description}}


def channel_item(channel_id: str, title: str) -> dict:
    return {"id": channel_id, "snippet": {"title": title},
            "contentDetails": {"relatedPlaylists": {"uploads": "UU" + channel_id[2:]}}}


def answers(**changed) -> dict:
    out = {v: item(v) for v in ALL_VIDEOS}
    del out[DELETED]
    out[PRIVATE] = item(PRIVATE, privacy="private")
    out[UNLISTED] = item(UNLISTED, privacy="unlisted")
    out[CHAPTERS] = item(CHAPTERS, description="0:00 Start\n5:00 Middle\n10:00 End")
    return out | changed


class FakeYouTube:
    def __init__(self, videos: dict | None = None, fail_on: int | None = None, error: Exception | None = None) -> None:
        self.videos = answers() if videos is None else videos
        self.channels = {"UCkeep": channel_item("UCkeep", "Renamed channel")}
        self.calls: list[tuple[str, list[str]]] = []
        self.fail_on = fail_on
        self.error = error or YouTubeError("YouTube request 'videos' failed: ConnectTimeout")

    async def lookup(self, resource: str, ids: list[str], parts: str) -> list[dict]:
        self.calls.append((resource, list(ids)))
        if self.fail_on is not None and len(self.calls) >= self.fail_on:
            raise self.error
        source = self.videos if resource == "video" else self.channels
        return [source[i] for i in ids if i in source]

    @property
    def asked(self) -> set[str]:
        return {i for kind, ids in self.calls if kind == "video" for i in ids}


class Db:
    def __init__(self, url: str) -> None:
        self.engine = create_async_engine(url, poolclass=NullPool)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    def sql(self, statement: str, **params) -> list:
        async def go():
            async with self.sessions() as session, session.begin():
                result = await session.execute(text(statement), params)
                return list(result.all()) if result.returns_rows else []
        return asyncio.run(go())

    def call(self, function, *args, **kwargs):
        async def go():
            async with self.sessions() as session, session.begin():
                return await function(session, *args, **kwargs)
        return asyncio.run(go())

    def snapshot(self) -> dict:
        tables = [r[0] for r in self.sql("select tablename from pg_tables where schemaname = 'public' order by 1")]
        return {t: sorted(json.dumps(r[0], sort_keys=True) for r in self.sql(f"select to_jsonb(x) from {t} x")) for t in tables}

    def refresh(self, youtube, **kwargs):
        kwargs.setdefault("older_than", OLDER)
        return asyncio.run(youtube_refresh.refresh(self.sessions, youtube, **kwargs))


@pytest.fixture(scope="module")
def cluster():
    with throwaway_cluster() as made:
        yield made


@pytest.fixture
def db(cluster, monkeypatch):
    monkeypatch.setattr(get_settings(), "subject_cores", True)
    return Db(cluster.database())


def segment(video_id: str, start: int = 60, **extra) -> dict:
    return {"youtube_id": video_id, "start_s": start, "end_s": start + 120, "score": 0.9, "coverage": 3.0, "depth": "working",
            "clarity": 3.0, "summary": f"Summary from {video_id}", "preferred_channel": False, "low_confidence": False}


def shown(video_id: str, role: str = "primary", **extra) -> dict:
    return segment(video_id) | {"ref": f"{video_id}:60-180", "role": role, "shared_with": [], "veto_reason": ""} | extra


def seed_generated(db: Db) -> dict:
    ids = {"roadmap": "00000000-0000-0000-0000-000000000001", "module": "00000000-0000-0000-0000-000000000002"}
    r, m = ids["roadmap"], ids["module"]
    db.sql("insert into auth.users (id, email) values (:u, 'a@example.com') on conflict do nothing", u=USER)
    db.sql("insert into roadmaps (id, user_id, title, topics, status) values (:r, :u, 'Mine', '{rag}', 'ready')", r=r, u=USER)
    db.sql("insert into modules (id, roadmap_id, title, position) values (:m, :r, 'One', 1)", m=m, r=r)
    steps = {
        "kept": ([segment(KEPT), segment(DELETED, 300)], [shown(KEPT), shown(DELETED, "follow_up")]),
        "lost": ([segment(DELETED)], [shown(DELETED), dict(NOTE)]),
        "private": ([segment(PRIVATE), segment(UNLISTED)], [shown(PRIVATE), shown(UNLISTED, "follow_up")]),
        "unbuilt": ([segment(DELETED)], []),
    }
    for position, (slug, (candidates, chosen)) in enumerate(steps.items(), 1):
        concept = f"00000000-0000-0000-0000-00000000001{position}"
        ids[slug] = concept
        db.sql("""insert into concepts (id, roadmap_id, module_id, slug, title, level) values (:c, :r, :m, :s, :s, 'core')""",
               c=concept, r=r, m=m, s=slug)
        db.sql("""insert into path_steps (roadmap_id, position, concept_id, segments, chosen_segments, built_at)
                  values (:r, :p, :c, cast(:s as jsonb), cast(:h as jsonb), case when :built then now() end)""",
               r=r, p=position, c=concept, s=json.dumps(candidates), h=json.dumps(chosen), built=bool(chosen))
    db.sql("insert into progress (user_id, roadmap_id, concept_id, status) values (:u, :r, :c, 'done')", u=USER, r=r, c=ids["lost"])
    for video in (KEPT, DELETED, PRIVATE, UNLISTED, CHAPTERS):
        source = "chapters" if video == CHAPTERS else "supadata"
        resource = db.sql("""insert into resources (kind, url, youtube_id, title, channel_id, channel_title, duration_s, description,
                                                    chapters, has_transcript, transcript_source, fetched_at, meta_embedding,
                                                    raw_segments)
                             values ('video', :url, :y, 'Old title', 'UCkeep', 'Old channel', 900, '', cast(:ch as jsonb), true,
                                     :src, now(), '[1]', '[]') returning id""",
                          url=f"https://www.youtube.com/watch?v={video}", y=video, src=source,
                          ch=json.dumps([{"title": "Before", "start_s": 0}]) if video == CHAPTERS else "[]")[0][0]
        chunk = db.sql("""insert into transcript_chunks (resource_id, start_s, end_s, text, embedding)
                          values (:r, 0, 60, 'words', '[1]') returning id""", r=resource)[0][0]
        db.sql("""insert into segment_judgements (concept_key, chunk_id, coverage, depth, clarity, evidence, model)
                  values ('k', :c, 3, 'working', 3, 'e', 'm')""", c=chunk)
        db.sql("""insert into concept_candidates (roadmap_id, concept_id, resource_id, score, signals)
                  values (:r, :c, :res, 1, '{"similarity": 0.8, "duration_s": 111}')""", r=r, c=ids["kept"], res=resource)
    db.sql("""insert into jobs (roadmap_id, user_id, kind, status, counts) values (:r, :u, 'resolve_module', 'done',
              cast(:c as jsonb))""", r=r, u=USER,
           c=json.dumps({"credits_used": 2, f"rating_module:{m}": {"result": "used", "videos": {KEPT: {"kept": 3}, DELETED: {"lost": 2}}}}))
    db.sql("insert into channels (channel_id, handle, title) values ('UCkeep', '@k', 'Old'), ('UCgone', '@g', 'Gone')")
    return ids


def seed_curated(db: Db) -> str:
    db.sql("insert into auth.users (id, email) values (:u, 'a@example.com') on conflict do nothing", u=USER)
    file = fakes_curated.file_of(fakes_curated.roadmap(modules=1, per_module=2))
    roadmap_id, _ = db.call(curated_repo.apply_import, None, USER, file, seen_version=0)
    return roadmap_id


def seed_core(db: Db) -> str:
    db.sql("insert into auth.users (id, email) values (:u, 'a@example.com') on conflict do nothing", u=USER)
    core, problems = core_check.read(json.dumps(fakes_cores.alpha()))
    assert core is not None, problems
    db.call(core_repo.publish, core, similarity={}, private_terms=["nothing-to-find"], today=date(2026, 12, 27))
    return db.call(core_repo.copy_core, USER, "ztest-alpha").roadmap_id


def age(db: Db, days: int = 30) -> None:
    for table, column in (("resources", "created_at"), ("roadmap_versions", "created_at"), ("field_maps", "created_at"),
                          ("channels", "fetched_at"), ("path_steps", "built_at"), ("roadmaps", "created_at")):
        db.sql(f"update {table} set {column} = now() - make_interval(days => :d) where {column} is not null", d=days)


def seed(db: Db) -> dict:
    ids = seed_generated(db)
    ids["curated"] = seed_curated(db)
    ids["core"] = seed_core(db)
    age(db)
    return ids


def path_of(db: Db, roadmap: str) -> dict:
    view = db.call(path_repo.load_path, UUID(roadmap), USER)
    return {s.concept_slug: s for s in view.steps}


def curated_steps(db: Db, roadmap: str) -> list:
    view = db.call(curated_view_repo.load_stage, UUID(roadmap), "one", USER)
    return view.steps


def test_every_place_that_holds_youtube_data_is_refreshed(db):
    ids = seed(db)
    youtube = FakeYouTube()

    outcome = db.refresh(youtube)

    assert outcome.status == "done", outcome.reason
    assert youtube.asked == set(ALL_VIDEOS)
    assert db.sql("select title, channel_title, meta_embedding from resources where youtube_id = :y", y=KEPT) == \
        [(f"New title {KEPT}", "New channel name", None)]
    assert {r[0] for r in db.sql("select signals->>'duration_s' from concept_candidates")} == {"900"}
    assert db.sql("select title, uploads_playlist_id from channels") == [("Renamed channel", "UUkeep")]
    for step in curated_steps(db, ids["curated"]):
        assert [(v.title, v.channel_title, v.duration_s) for v in step.videos.values()] == \
            [(f"New title {v}", "New channel name", 900) for v in step.videos]
    files = db.sql("select file from roadmap_versions")[0][0]
    assert {v["title"] for v in files["videos"].values()} == {f"New title {v}" for v in CURATED}
    beside = [x for c in files["roadmap"]["concepts"] for x in c["resources"] if x["type"] == "video"]
    assert sorted((x["title"], x["channel"]) for x in beside) == [(f"New title {v}", "New channel name") for v in sorted(CURATED)]
    curated_repo.desired_of(files)
    assert {c["resources"][0]["title"] for c in PublishedCore.model_validate(db.sql("select map from field_maps")[0][0])
            .model_dump(mode="json")["core"]["concepts"] if c["resources"] and c["resources"][0]["type"] == "video"} == {f"New title {CORE}"}
    stored = PublishedCore.model_validate(db.sql("select map from field_maps")[0][0])
    assert stored.core.videos[CORE].title == f"New title {CORE}"
    assert path_of(db, ids["core"])["ztest-alpha.one"].videos[CORE].title == f"New title {CORE}"
    assert {r[0] for r in db.sql("select item_id from youtube_items where kind = 'video'")} == set(ALL_VIDEOS) - {DELETED, PRIVATE}


def test_changed_chapters_replace_the_pieces_that_were_made_from_the_old_ones(db):
    seed(db)
    db.refresh(FakeYouTube())
    assert db.sql("""select r.has_transcript, r.transcript_source, count(c.id) from resources r
                     left join transcript_chunks c on c.resource_id = r.id where r.youtube_id = :y group by r.id""", y=CHAPTERS) == \
        [(False, "none", 0)]
    assert db.sql("""select count(*) from transcript_chunks c join resources r on r.id = c.resource_id
                     where r.youtube_id = :y""", y=KEPT) == [(1,)]


def test_only_items_older_than_the_limit_are_asked_for(db):
    seed(db)
    age(db, 12)
    db.sql("update channels set fetched_at = now()")
    youtube = FakeYouTube()
    assert db.refresh(youtube).status == "done"
    assert youtube.asked == set()

    db.sql("update resources set created_at = now() - interval '14 days' where youtube_id = :y", y=KEPT)
    youtube = FakeYouTube()
    db.refresh(youtube)
    assert youtube.asked == {KEPT}

    youtube = FakeYouTube()
    db.refresh(youtube)
    assert youtube.asked == set(), "just checked, so not due again"


def test_a_gone_or_private_video_loses_its_data_and_the_roadmap_says_so(db):
    ids = seed(db)
    ticks = db.sql("select * from progress")

    assert db.refresh(FakeYouTube()).status == "done"

    for video in (DELETED, PRIVATE):
        assert db.sql("select 1 from resources where youtube_id = :y", y=video) == []
        for table in ("path_steps", "jobs", "roadmap_versions", "field_maps", "youtube_items"):
            assert db.sql(f"select 1 from {table} t where to_jsonb(t)::text like :p", p=f"%{video}%") == [], (table, video)
    assert db.sql("select count(*) from transcript_chunks") == [(2,)]
    assert db.sql("select count(*) from segment_judgements") == [(2,)]

    path = path_of(db, ids["roadmap"])
    assert [(s.youtube_id, s.role) for s in path["kept"].segments] == [(KEPT, "primary")]
    assert (path["kept"].unavailable_videos, path["kept"].gap) == (1, False)
    assert (path["lost"].unavailable_videos, path["lost"].gap, path["lost"].segments) == (1, True, [])
    assert [f.summary for f in path["lost"].fallback] == ["My note."]
    assert [(s.youtube_id, s.role) for s in path["private"].segments] == [(UNLISTED, "primary")]
    assert path["private"].unavailable_videos == 1
    assert (path["unbuilt"].unavailable_videos, path["unbuilt"].gap) == (0, True)
    assert db.call(repo.module_progress, ids["roadmap"], ids["module"])[:2] == (4, 4), "every step still counts as looked for"
    assert db.sql("select * from progress") == ticks and path["lost"].done
    assert db.sql("select counts->'credits_used' from jobs") == [(2,)]


def test_a_gone_curated_video_is_shown_as_unavailable_and_the_saved_file_still_loads(db):
    ids = seed(db)
    videos = answers()
    del videos[CURATED[0]]
    del videos[CORE]

    assert db.refresh(FakeYouTube(videos)).status == "done"

    first, second = curated_steps(db, ids["curated"])
    assert (first.unavailable_videos, first.gap, first.segments, first.videos) == (1, True, [], {})
    assert (second.unavailable_videos, [s.youtube_id for s in second.segments]) == (0, [CURATED[1]])
    stored = db.sql("select file from roadmap_versions")[0][0]
    assert list(stored["videos"]) == [CURATED[1]]
    assert [c["id"] for c in stored["roadmap"]["concepts"]] == ["c1", "c2"]
    curated_repo.desired_of(stored)

    one = path_of(db, ids["core"])["ztest-alpha.one"]
    assert (one.unavailable_videos, one.segments, [f.kind for f in one.fallback]) == (1, [], ["note"])
    core = PublishedCore.model_validate(db.sql("select map from field_maps")[0][0])
    assert core.core.videos == {}
    again = db.call(core_repo.copy_core, USER, "ztest-alpha")
    assert path_of(db, again.roadmap_id)["ztest-alpha.one"].segments == []


def test_rebuilding_a_path_keeps_the_notice_until_there_is_another_video(db):
    ids = seed(db)
    db.refresh(FakeYouTube())
    step = path_repo.SavedStep(ids["lost"], [], True, "why")
    db.call(path_repo.save_steps, ids["roadmap"], [step])
    assert path_of(db, ids["roadmap"])["lost"].unavailable_videos == 1

    db.call(path_repo.save_steps, ids["roadmap"],
            [path_repo.SavedStep(ids["lost"], [path_repo.PathSegment.model_validate(shown(KEPT))], False, "why")])
    assert path_of(db, ids["roadmap"])["lost"].unavailable_videos == 0


def refused(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"errors": [{"reason": reason}]}})


def timeout(request):
    raise httpx.ConnectTimeout("no answer")


@pytest.mark.parametrize("handler", [
    lambda request: refused(403, "quotaExceeded"),
    lambda request: refused(403, "keyInvalid"),
    lambda request: refused(500, "backendError"),
    timeout,
    lambda request: httpx.Response(200, text="<html>not json</html>"),
    lambda request: httpx.Response(200, json={}),
    lambda request: httpx.Response(200, json={"kind": "youtube#videoListResponse"}),
], ids=["quota", "bad-key", "server-error", "timeout", "not-json", "empty-body", "no-item-list"])
def test_a_failed_request_never_counts_as_gone(db, handler):
    seed(db)
    before = db.snapshot()
    client = YouTubeClient("key", MemoryLedger(), httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    outcome = db.refresh(client)

    assert outcome.status == "stopped" and outcome.counts["videos_gone"] == 0
    after = db.snapshot()
    after.pop("youtube_refresh_runs"), before.pop("youtube_refresh_runs")
    assert after == before


def test_our_own_daily_cap_stops_the_run_the_same_way(db):
    seed(db)
    outcome = db.refresh(FakeYouTube(fail_on=1, error=BudgetExceeded("youtube_units", 8000, 1, 8000)))
    assert (outcome.status, outcome.counts["videos_checked"]) == ("stopped", 0)
    assert db.sql("select count(*) from resources") == [(5,)]


def test_a_second_request_that_fails_does_not_delete_the_missing_ones(db):
    seed(db)
    outcome = db.refresh(FakeYouTube(fail_on=2))
    assert outcome.status == "stopped"
    assert db.sql("select count(*) from resources where youtube_id = :y", y=DELETED) == [(1,)]


def test_a_video_missing_from_one_answer_is_asked_for_again(db):
    seed(db)

    class Flaky(FakeYouTube):
        async def lookup(self, resource, ids, parts):
            found = await super().lookup(resource, ids, parts)
            return [f for f in found if f["id"] != KEPT] if len(self.calls) == 1 else found

    assert db.refresh(Flaky()).status == "done"
    assert db.sql("select count(*) from resources where youtube_id = :y", y=KEPT) == [(1,)]


def test_most_of_a_batch_disappearing_stops_until_allowed(db):
    seed(db)
    for n in range(12):
        db.sql("""insert into resources (kind, url, youtube_id, title, created_at)
                  values ('video', :u, :y, 't', now() - interval '30 days')""", u=f"u{n}", y=f"mass{n:07d}")
    outcome = db.refresh(FakeYouTube({}))
    assert outcome.status == "stopped" and "--allow-many-gone" in outcome.reason
    assert db.sql("select count(*) from resources") == [(17,)]

    assert db.refresh(FakeYouTube({}), allow_many_gone=True).status == "done"
    assert db.sql("select count(*) from resources") == [(0,)]


def many(db: Db, count: int = 120) -> list[str]:
    names = [f"many{n:07d}" for n in range(count)]
    for n, name in enumerate(names):
        db.sql("""insert into resources (kind, url, youtube_id, title, created_at)
                  values ('video', :y, :y, 'Old title', now() - interval '60 days' + make_interval(secs => cast(:n as int)))""", y=name, n=n)
    return names


def test_a_run_stopped_halfway_keeps_its_work_and_the_next_one_does_the_rest(db):
    names = many(db)
    everything = {n: item(n) for n in names}

    first = db.refresh(FakeYouTube(everything, fail_on=2))

    assert (first.status, first.counts["videos_checked"]) == ("stopped", 50)
    assert db.sql("select count(*) from resources where title <> 'Old title'") == [(50,)]
    assert db.sql("select count(*) from resources") == [(120,)]

    youtube = FakeYouTube(everything)
    second = db.refresh(youtube)
    assert (second.status, second.counts["videos_checked"]) == ("done", 70)
    assert youtube.asked == set(names[50:])
    assert db.sql("select count(*) from resources where title = 'Old title'") == [(0,)]
    assert db.sql("select status from youtube_refresh_runs order by started_at") == [("stopped",), ("done",)]


def test_a_crash_while_writing_leaves_that_batch_untouched(db, monkeypatch):
    names = many(db, 60)
    everything = {n: item(n) for n in names}
    real, calls = store._apply_cores, []

    async def crash_on_the_second_batch(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("the machine went away")
        await real(*args, **kwargs)

    monkeypatch.setattr(store, "_apply_cores", crash_on_the_second_batch)
    assert db.refresh(FakeYouTube(everything)).status == "failed"
    assert db.sql("select count(*) from resources where title = 'Old title'") == [(10,)]
    assert db.sql("select count(*) from youtube_items") == [(50,)]

    monkeypatch.setattr(store, "_apply_cores", real)
    assert db.refresh(FakeYouTube(everything)).status == "done"
    assert db.sql("select count(*) from resources where title = 'Old title'") == [(0,)]


def test_a_run_that_was_killed_is_marked_as_failed_by_the_next(db):
    db.sql("insert into youtube_refresh_runs default values")
    db.refresh(FakeYouTube({}))
    assert db.sql("select status, stop_reason from youtube_refresh_runs order by started_at")[0] == ("failed", "it did not finish")


def run_cli(db: Db, capsys, *argv: str, youtube=None) -> tuple[int, str]:
    code = asyncio.run(refresh_youtube.run(refresh_youtube.parse(list(argv)), db.engine, youtube))
    return code, capsys.readouterr().out


def test_the_dry_run_shows_counts_and_cost_and_changes_nothing(db, capsys):
    seed(db)
    before = db.snapshot()
    youtube = FakeYouTube()

    code, out = run_cli(db, capsys, youtube=youtube)

    assert code == 0 and db.snapshot() == before and youtube.calls == []
    assert "Database (LOCAL): host=127.0.0.1" in out and "user=postgres" in out and "DRY RUN" in out
    assert "Stored videos: 8, due: 8" in out and "Stored channels: 2, due: 2" in out
    assert "Quota: 2 YouTube units" in out and "Oldest stored item: 30 days" in out
    assert "     5  resources rows" in out


def test_the_dry_run_works_before_the_migration_and_writing_refuses(cluster, capsys):
    db = Db(cluster.database(skip=("015",)))
    many(db, 3)
    before = db.snapshot()

    code, out = run_cli(db, capsys)
    assert code == 0 and "Stored videos: 3, due: 3" in out and "Migration 015 has not run" in out

    youtube = FakeYouTube()
    code, out = run_cli(db, capsys, "--write", youtube=youtube)
    assert code == 2 and "REFUSED" in out and youtube.calls == [] and db.snapshot() == before


def test_writing_needs_the_flag_and_reports_how_it_ended(db, capsys):
    seed(db)
    code, out = run_cli(db, capsys, "--write", youtube=FakeYouTube(fail_on=1))
    assert code == 1 and "STOPPED EARLY" in out and "Mode: WRITE" in out

    code, out = run_cli(db, capsys, "--write", youtube=FakeYouTube())
    assert code == 0 and "Finished." in out and "videos_gone: 2" in out


def test_the_connection_line_never_holds_the_password():
    from sqlalchemy.engine import make_url
    line = refresh_youtube.describe_database(make_url("postgresql+asyncpg://postgres.abc:S3CRET@pooler.example.com:5432/postgres"))
    assert line == "Database (REMOTE): host=pooler.example.com port=5432 database=postgres user=postgres.abc"


def test_each_run_is_logged_and_health_can_read_the_last_success(db):
    seed(db)
    assert db.call(store.health_facts) == (None, None)

    db.refresh(FakeYouTube(fail_on=1))
    last, oldest = db.call(store.health_facts)
    assert last is None and oldest is not None

    db.refresh(FakeYouTube())
    last, oldest = db.call(store.health_facts)
    assert last is not None and rules.age_days(oldest, last) == 0
    status, counts = db.sql("select status, counts from youtube_refresh_runs order by started_at desc limit 1")[0]
    assert status == "done" and counts["videos_gone"] == 2


def test_the_new_tables_are_closed_to_the_browser_roles(db):
    for table in ("youtube_items", "youtube_refresh_runs"):
        for role in ("anon", "authenticated"):
            assert db.sql("select has_table_privilege(:r, :t, 'select')", r=role, t=table) == [(False,)]


def health() -> dict:
    from app.main import app
    youtube_status.forget()
    return TestClient(app).get("/health").json()


def test_health_shows_the_last_successful_run_and_the_age_of_the_oldest_item(db, monkeypatch):
    seed(db)
    monkeypatch.setattr(youtube_status, "_read", lambda: _facts(db))
    assert (health()["youtube_last_refresh"], health()["youtube_oldest_days"]) == (None, None)

    db.refresh(FakeYouTube(fail_on=1))
    assert (health()["youtube_last_refresh"], health()["youtube_oldest_days"]) == (None, 30)

    db.refresh(FakeYouTube())
    body = health()
    assert body["youtube_last_refresh"].startswith("20") and body["youtube_oldest_days"] == 0


async def _facts(db: Db):
    async with db.sessions() as session:
        return await store.health_facts(session)


def test_health_still_answers_when_the_database_cannot(monkeypatch):
    async def down():
        raise OSError("no database")
    monkeypatch.setattr(youtube_status, "_read", down)
    body = health()
    assert (body["status"], body["youtube_last_refresh"], body["youtube_oldest_days"]) == ("ok", None, None)


def test_check_mode_reports_what_a_write_would_do_and_writes_nothing_before_the_migration(cluster, monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "subject_cores", True)
    db = Db(cluster.database(skip=("015",)))
    seed(db)
    before = db.snapshot()
    youtube = FakeYouTube()

    code, out = run_cli(db, capsys, "--check", "--all", youtube=youtube)

    assert code == 0, out
    assert db.snapshot() == before
    assert "Mode: CHECK" in out and "Videos asked about: 8 of 8 stored" in out
    assert "  found: 6" in out and "  gone or private: 2" in out and "  not checked (request failed): 0" in out
    assert f"  {DELETED}  not returned (deleted or private)  |  Old title" in out
    assert f"  {PRIVATE}  private  |  Old title" in out
    assert "(6 videos would change)" in out
    assert "       6  title " in out, "also the titles that are only in a saved file or a subject core"
    assert "chapters" in out and "description" in out
    assert "Channels asked about: 2 of 2 stored, found: 1, gone: 1" in out and "  gone: UCgone  |  Gone" in out
    assert "Failed requests: 0" in out
    assert f"Quota used by this check: {len(youtube.calls)} YouTube units" in out


def test_check_mode_says_what_failed_and_does_not_count_it_as_gone(db, capsys):
    names = many(db)
    everything = {n: item(n) for n in names}

    code, out = run_cli(db, capsys, "--check", "--all", youtube=FakeYouTube(everything, fail_on=2))

    assert code == 1
    assert "  found: 50" in out and "  gone or private: 0" in out and "  not checked (request failed): 70" in out
    assert "Failed requests: 2" in out and "ConnectTimeout" in out
    assert "Quota used by this check: 3 YouTube units" in out


def test_check_mode_finds_no_change_after_a_write(db, capsys):
    seed(db)
    db.refresh(FakeYouTube())

    code, out = run_cli(db, capsys, "--check", "--all", youtube=FakeYouTube())

    assert code == 0 and "(0 videos would change)" in out and "Channel fields that would change:\n  none" in out


def test_check_mode_warns_when_a_write_would_stop(db, capsys):
    many(db, 12)
    code, out = run_cli(db, capsys, "--check", youtube=FakeYouTube({}))
    assert code == 0 and "WARNING: 12 of the 12 videos" in out and "--allow-many-gone" in out


def test_check_mode_counts_quota_in_memory_only(db, capsys, monkeypatch):
    seed(db)
    db.sql("insert into api_usage (day, service, amount) values (current_date, 'youtube_units', 7)")
    ledgers = []

    class Client(FakeYouTube):
        async def aclose(self):
            pass

    def build(key, ledger):
        ledgers.append(ledger)
        return Client()

    monkeypatch.setattr(get_settings(), "youtube_api_key", "key")
    monkeypatch.setattr(refresh_youtube, "YouTubeClient", build)

    code, out = run_cli(db, capsys, "--check", "--all")

    assert code == 0 and "The app had counted 7 of 8000 today" in out
    assert isinstance(ledgers[0], MemoryLedger) and ledgers[0].amounts == {"youtube_units": 7}
    assert db.sql("select amount from api_usage where service = 'youtube_units'") == [(7,)]


def test_check_and_write_cannot_be_asked_for_together():
    with pytest.raises(SystemExit):
        refresh_youtube.parse(["--check", "--write"])


def test_the_app_runs_normally_before_the_migration(cluster, monkeypatch):
    monkeypatch.setattr(get_settings(), "subject_cores", True)
    db = Db(cluster.database(skip=("015",)))
    ids = seed(db)
    monkeypatch.setattr(youtube_status, "_read", REAL_HEALTH_READ)
    monkeypatch.setattr(youtube_status, "SessionLocal", db.sessions)

    assert db.call(store.health_facts) == (None, None), "answered without asking for the missing table"
    body = health()
    assert (body["status"], body["youtube_last_refresh"], body["youtube_oldest_days"]) == ("ok", None, None)

    path = path_of(db, ids["roadmap"])
    assert [s.youtube_id for s in path["kept"].segments] == [KEPT, DELETED] and path["kept"].unavailable_videos == 0
    assert [s.unavailable_videos for s in curated_steps(db, ids["curated"])] == [0, 0]
    db.call(path_repo.save_steps, ids["roadmap"], [path_repo.SavedStep(ids["lost"], [], True, "why")])
    assert path_of(db, ids["roadmap"])["lost"].segments == []
    assert db.call(core_repo.copy_core, USER, "ztest-alpha").roadmap_id
    assert db.call(erase_repo.stored, USER)[0]
    assert db.call(erase_repo.erase_roadmap, USER, UUID(ids["roadmap"]), 30) == 1
