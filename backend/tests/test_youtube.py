"""
test_youtube.py - YouTube client with a fake HTTP layer. Responses are SYNTHETIC (hand-built in the documented
API v3 shape), not recorded: no quota was spent writing these tests.

Why: unit accounting must be exact (the daily cap is shared), the key must never leak into errors, and the
duration and chapter parsers decide which videos the scout can use.
"""
import asyncio
import json

import httpx
import pytest

from app.ingestion.ledger import BudgetExceeded, MemoryLedger
from app.agents.channel_scout import catalog_text
from app.ingestion.ingest import chapters_as_segments
from app.ingestion.youtube import YouTubeClient, YouTubeError, facts_from, parse_chapters, parse_duration, parse_video

KEY = "SECRET-KEY-123"


@pytest.mark.parametrize("text,seconds", [("PT1H2M3S", 3723), ("PT45S", 45), ("PT10M", 600), ("PT2H", 7200), ("P0D", 0), ("P1DT1H", 90000)])
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("bad", ["", "1:02:03", "PT-5S", "hello"])
def test_parse_duration_rejects_garbage(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


DESC = """In this video we cover RAG.

00:00 Intro
02:30 - Chunking strategies
(10:05) Embeddings
1:02:15 | Evaluation
Links: https://example.com"""


def test_parse_chapters_reads_various_timestamp_styles():
    chapters = parse_chapters(DESC, duration_s=4000)
    assert [(c.start_s, c.title) for c in chapters] == [(0, "Intro"), (150, "Chunking strategies"), (605, "Embeddings"), (3735, "Evaluation")]


@pytest.mark.parametrize("desc", [
    "00:00 Intro\n01:00 Only two",                                   # fewer than 3
    "01:00 A\n02:00 B\n03:00 C",                                    # does not start at 0:00
    "00:00 A\n05:00 B\n03:00 C",                                    # times go backwards
    "see you at 12:30 tomorrow",                                    # a timestamp inside prose is not a chapter line
    "",
])
def test_parse_chapters_follows_youtubes_rules(desc):
    assert parse_chapters(desc) == []


def test_parse_chapters_ignores_chapters_beyond_the_video_length():
    assert parse_chapters("00:00 A\n01:00 B\n99:00 C", duration_s=300) == []


def video_item(vid, caption="true", duration="PT20M"):
    return {"id": vid, "snippet": {"title": f"Title {vid}", "description": DESC, "channelId": "UCx", "channelTitle": "Chan",
                                   "publishedAt": "2026-01-01T00:00:00Z"},
            "contentDetails": {"duration": duration, "caption": caption}}


def test_parse_video_maps_fields():
    v = parse_video(video_item("abc", caption="false", duration="PT2H"))
    assert (v.youtube_id, v.duration_s, v.has_captions, v.channel_id) == ("abc", 7200, False, "UCx")
    assert len(v.chapters) == 4 and v.url.endswith("abc")


class Fake:
    """Records requests and answers from a function."""

    def __init__(self, answer):
        self.requests, self.answer = [], answer

    def client(self, ledger):
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return self.answer(request)
        return YouTubeClient(KEY, ledger, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def ok(payload):
    return httpx.Response(200, json=payload)


def test_channel_by_handle_costs_one_unit_and_sends_the_key():
    fake, ledger = Fake(lambda r: ok({"items": [{"id": "UC1", "snippet": {"title": "T"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})), MemoryLedger()
    info = asyncio.run(fake.client(ledger).channel_by_handle("@t"))
    assert (info.channel_id, info.uploads_playlist_id) == ("UC1", "UU1")
    assert asyncio.run(ledger.used("youtube_units")) == 1
    assert fake.requests[0].url.params["key"] == KEY and fake.requests[0].url.params["forHandle"] == "@t"


def test_unknown_handle_returns_none():
    assert asyncio.run(Fake(lambda r: ok({})).client(MemoryLedger()).channel_by_handle("@nobody")) is None


def test_upload_listing_pages_until_the_cap_and_counts_one_unit_per_page():
    def answer(request):
        token = request.url.params.get("pageToken")
        n = int(request.url.params["maxResults"])
        start = 0 if token is None else 50
        items = [{"contentDetails": {"videoId": f"v{start + i}"}} for i in range(n)]
        return ok({"items": items, "nextPageToken": "next"})
    fake, ledger = Fake(answer), MemoryLedger()
    ids = asyncio.run(fake.client(ledger).list_upload_ids("UU1", cap=120))
    assert len(ids) == 120 and len(fake.requests) == 3 and asyncio.run(ledger.used("youtube_units")) == 3


def test_upload_listing_stops_when_there_is_no_next_page():
    fake = Fake(lambda r: ok({"items": [{"contentDetails": {"videoId": "a"}}]}))
    assert asyncio.run(fake.client(MemoryLedger()).list_upload_ids("UU1", cap=150)) == ["a"] and len(fake.requests) == 1


def test_video_details_batches_of_50_and_removes_duplicates():
    fake = Fake(lambda r: ok({"items": [video_item(i) for i in r.url.params["id"].split(",")]}))
    ledger = MemoryLedger()
    ids = [f"v{i}" for i in range(120)] + ["v0", "v1"]
    videos = asyncio.run(fake.client(ledger).video_details(ids))
    assert len(videos) == 120 and len(fake.requests) == 3 and asyncio.run(ledger.used("youtube_units")) == 3


def test_search_is_the_expensive_fallback_and_counted_at_100_units():
    fake = Fake(lambda r: ok({"items": [{"id": {"videoId": "x"}}, {"id": {"kind": "channel"}}]}))
    ledger = MemoryLedger()
    assert asyncio.run(fake.client(ledger).search_video_ids("rag")) == ["x"]
    assert asyncio.run(ledger.used("youtube_units")) == 100


def test_nothing_is_sent_once_the_daily_cap_is_reached():
    fake, ledger = Fake(lambda r: ok({})), MemoryLedger()
    asyncio.run(ledger.spend("youtube_units", 7950))
    with pytest.raises(BudgetExceeded):
        asyncio.run(fake.client(ledger).search_video_ids("rag"))
    assert fake.requests == []


def test_errors_never_contain_the_key_or_url():
    body = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
    fake = Fake(lambda r: httpx.Response(403, json=body))
    with pytest.raises(YouTubeError) as info:
        asyncio.run(fake.client(MemoryLedger()).channel_by_handle("@t"))
    assert "403" in str(info.value) and "quotaExceeded" in str(info.value)
    assert KEY not in str(info.value) and "googleapis" not in str(info.value)

    def boom(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")
    with pytest.raises(YouTubeError) as info2:
        asyncio.run(Fake(boom).client(MemoryLedger()).channel_by_handle("@t"))
    assert KEY not in str(info2.value) and "ConnectError" in str(info2.value)


@pytest.mark.parametrize("prefix", ["⌨️ ", "⌨️ (", "🎥 - ", "► ", "⭐️⭐️ ", "  • "])
def test_parse_chapters_accepts_a_symbol_before_the_time(prefix):
    close = ")" if prefix.endswith("(") else ""
    description = "\n".join(f"{prefix}{stamp}{close} {name}" for stamp, name in (("0:00", "Intro"), ("1:00", "Keys"), ("2:00", "Joins")))
    assert [(c.start_s, c.title) for c in parse_chapters(description)] == [(0, "Intro"), (60, "Keys"), (120, "Joins")]


@pytest.mark.parametrize("desc,starts", [
    ("0:00 A\n1:00 B\n0:30 late\n2:00 C", [0, 60, 120]),                 # one line goes backwards
    ("0:00 A\n1:00 B\n59:00 typo\n2:00 C\n3:00 D", [0, 60, 120, 180]),     # one time far too high: only that line is lost
    ("9:00 see also\n0:00 A\n1:00 B\n2:00 C", [0, 60, 120]),               # a timed line before the list
    ("0:00 A\n1:00 B\n1:00 again\n2:00 C", [0, 60, 120]),
])
def test_parse_chapters_skips_a_line_out_of_order(desc, starts):
    assert [c.start_s for c in parse_chapters(desc)] == starts


def test_parse_chapters_is_quick_on_divider_lines():
    assert parse_chapters(("=" * 5000 + " x\n" + "➖" * 5000 + "\n") * 5) == []


# ---------------------------------------------------------------- "Title 2:15": the time at the end of the line

END_DESC = """Vector search, from the start. New videos every week at 6:00

Chapters:
Intro 0:00
• Exact search - 2:15

IVF and lists (4:45)
What is product quantisation? ........ 9:30
Recap: 1:02:15

Links: https://example.com"""
END_CHAPTERS = [(0, "Intro"), (135, "Exact search"), (285, "IVF and lists"), (570, "What is product quantisation?"), (3735, "Recap")]


def test_parse_chapters_reads_a_time_at_the_end_of_the_line():
    assert [(c.start_s, c.title) for c in parse_chapters(END_DESC, duration_s=4000)] == END_CHAPTERS


@pytest.mark.parametrize("desc", [
    "Intro 0:00\nKeys 1:00",                                                              # fewer than 3
    "Intro 1:00\nKeys 2:00\nJoins 3:00",                                                  # does not start at 0:00
    "Intro 0:00\nKeys 5:00\nJoins 3:00",                                                   # the times do not increase
    "We start at 0:00\nThen some words.\nThe demo is at 2:00\nMore words.\nQ and A is at 5:00",   # scattered sentences, not a list
    "The stream starts at 0:00.\nCome back at 2:00.\nWe stop at 5:00.",                        # the time does not end the line
    "Clip https://youtu.be/x?t= 0:00\nClip https://youtu.be/y 1:00\nClip https://youtu.be/z 2:00",
    "0:00\n1:00\n2:00",                                                                     # times without titles
    f"{'word ' * 30}0:00\n{'word ' * 30}1:00\n{'word ' * 30}2:00",                             # too long to be titles
])
def test_parse_chapters_does_not_take_sentences_for_chapters(desc):
    assert parse_chapters(desc) == []


def test_a_time_first_list_wins_over_lines_that_end_in_a_time():
    desc = "0:00 A\n1:00 B\n2:00 C\n\nUS start 0:00\nUK start 5:00\nIndia start 9:00\nLast start 10:00"
    assert [c.title for c in parse_chapters(desc)] == ["A", "B", "C"]


def test_parse_chapters_is_quick_on_long_lines_that_end_in_digits():
    assert parse_chapters(("1:" * 20000 + "\n" + " " * 20000 + "x 1:00\n") * 5) == []


def test_end_of_line_chapters_reach_video_search_and_hand_picked_checks():
    item = video_item("abcdefghijk", duration="PT2H")
    item["snippet"]["description"] = END_DESC
    video = parse_video(item)                                                              # StudyGraph's own search
    assert "Chapters: Intro; Exact search; IVF and lists" in catalog_text(video)
    assert [(s.text, s.start_s, s.end_s) for s in chapters_as_segments(video)][1] == ("Exact search", 135, 285)
    assert list(facts_from(item).chapters) == END_CHAPTERS                                 # the prompt pack and curated imports
