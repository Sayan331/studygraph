"""
test_resources_repo.py - the video cache's rules, with a fake session (no database).

The real SQL is checked by the live smoke test later; here we check what our code decides: states of cached
videos, "fetched_at written last", all-or-nothing arguments, and that metadata refresh never erases a transcript.
"""
import asyncio
from datetime import datetime, timezone

import pytest

from app.db import resources_repo as rr
from app.schemas.resources import Chunk, TranscriptSegment, VideoMeta


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows


class FakeSession:
    def __init__(self, rows=None):
        self.calls, self.rows = [], rows or []

    async def execute(self, statement, params=None):
        self.calls.append((" ".join(str(statement).split()), params))
        return FakeResult(self.rows)


def run(coro):
    return asyncio.run(coro)


NOW = datetime.now(timezone.utc)


def test_states_distinguish_transcript_none_and_unfetched():
    rows = [{"youtube_id": "a", "has_transcript": True, "transcript_source": "supadata", "fetched_at": NOW, "has_raw": True},
            {"youtube_id": "b", "has_transcript": False, "transcript_source": "none", "fetched_at": NOW, "has_raw": False},
            {"youtube_id": "c", "has_transcript": False, "transcript_source": None, "fetched_at": None, "has_raw": False},
            {"youtube_id": "d", "has_transcript": False, "transcript_source": "supadata", "fetched_at": None, "has_raw": True}]   # paid, not finished
    states = run(rr.video_states(FakeSession(rows), ["a", "b", "c", "d", "e"]))
    assert states == {"a": "transcript", "b": "none", "c": "unfetched", "d": "raw", "e": "unfetched"}
    assert run(rr.video_states(FakeSession(), [])) == {}


def test_save_transcript_locks_first_writes_chunks_and_sets_fetched_at_last():
    session = FakeSession()
    chunks = [Chunk(start_s=0, end_s=70, text="a"), Chunk(start_s=55, end_s=125, text="b")]
    segments = [TranscriptSegment(text="a", start_s=0, end_s=70)]
    run(rr.save_transcript(session, "rid", segments, chunks, [[0.1] * 3, [0.2] * 3]))
    sql = [c[0] for c in session.calls]
    assert sql[0].startswith("select pg_advisory_xact_lock") and sql[1].startswith("delete from transcript_chunks")
    assert sql[2].startswith("insert into transcript_chunks") and sql[-1].startswith("update resources set raw_segments")
    assert "fetched_at = now()" in sql[-1] and len(session.calls[2][1]) == 2
    assert session.calls[2][1][0]["v"] == "[0.1,0.1,0.1]"


def test_save_transcript_refuses_mismatched_vectors_before_touching_the_database():
    session = FakeSession()
    with pytest.raises(ValueError):
        run(rr.save_transcript(session, "rid", [], [Chunk(start_s=0, end_s=60, text="a")], []))
    assert session.calls == []


def test_upsert_video_never_overwrites_transcript_fields_and_keeps_an_existing_embedding():
    session = FakeSession([{"id": "uuid-1"}])
    video = VideoMeta(youtube_id="abc", title="T", channel_id="UC", duration_s=600)
    assert run(rr.upsert_video(session, video)) == "uuid-1"
    sql = session.calls[0][0]
    update_part = sql.split("do update set")[1]
    assert "has_transcript" not in update_part and "fetched_at" not in update_part and "raw_segments" not in update_part
    assert "coalesce(excluded.meta_embedding, resources.meta_embedding)" in update_part
    assert session.calls[0][1]["emb"] is None and session.calls[0][1]["url"].endswith("abc")


def test_mark_no_transcript_remembers_it():
    session = FakeSession()
    run(rr.mark_no_transcript(session, "rid"))
    assert "transcript_source = 'none'" in session.calls[0][0] and "fetched_at = now()" in session.calls[0][0]


def test_judgement_cache_roundtrip_shapes():
    from app.schemas.mapping import ChunkVerdict
    rows = [{"chunk_id": 5, "coverage": 3, "depth": "working", "clarity": 2, "evidence": "Explains overlap."}]
    got = run(rr.get_judgements(FakeSession(rows), "text chunking", [5, 6]))
    assert got[5].coverage == 3 and got[5].summary == "Explains overlap." and 6 not in got
    assert run(rr.get_judgements(FakeSession(rows), "k", [])) == {}
    session = FakeSession()
    run(rr.save_judgements(session, "k", {5: ChunkVerdict(ref="", coverage=2, depth="intro", clarity=1, summary="x")}, "m"))
    assert "on conflict (concept_key, chunk_id) do nothing" in session.calls[0][0] and session.calls[0][1][0]["m"] == "m"
    run(rr.save_judgements(session, "k", {}, "m"))
    assert len(session.calls) == 1


def test_save_raw_stores_segments_without_marking_the_video_complete_and_load_raw_reads_them_back():
    import json
    session = FakeSession()
    segs = [TranscriptSegment(text="hello", start_s=0, end_s=2)]
    run(rr.save_raw(session, "rid", segs, "supadata"))
    sql, params = session.calls[0]
    assert "raw_segments" in sql and "fetched_at" not in sql.split("set")[1].split("where")[0]      # fetched_at is NOT touched: still incomplete
    assert "where id = :r and fetched_at is null" in sql                                            # never overwrites a finished video
    assert json.loads(params["raw"])[0]["text"] == "hello"
    got = run(rr.load_raw(FakeSession([]), "yt"))
    assert got is None
    class OneRow(FakeSession):
        async def execute(self, statement, params=None):
            self.calls.append((str(statement), params))
            class R:
                def first(_):
                    return (params_json,)
            return R()
    params_json = json.dumps([s.model_dump() for s in segs])
    assert run(rr.load_raw(OneRow(), "yt"))[0].text == "hello"
