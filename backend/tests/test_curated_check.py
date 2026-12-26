"""
test_curated_check.py - one test per check of a curated roadmap file: a valid made-up file, one thing broken, the finding it must produce.

No network and no database: video facts and link answers are made up, and the end-to-end test uses a fake HTTP transport and the in-memory ledger.
"""
import asyncio
import copy
import json
import socket

import httpx
import pytest

from app.algorithms import curated_check as checks
from app.ingestion.ledger import MemoryLedger
from app.ingestion.link_check import open_links
from app.ingestion.youtube import YouTubeClient
from scripts import import_roadmap as script

VID, OTHER = "aaaaaaaaaaa", "bbbbbbbbbbb"
TERMS = ["Jane Doe", "Jane", "my thesis", "Plan 9"]


def concept(cid: str, module: str, title: str, **extra) -> dict:
    return {"id": cid, "module": module, "title": title, "level": "core", "description": "What it is.", "why_it_matters": "Why it matters.",
            "relates_to": "How it connects.", "resources": [], **extra}


def video(**extra) -> dict:
    return {"type": "video", "youtube_id": VID, "title": "Hashing explained", "channel": "Some Channel", "role": "primary",
            "start_s": 60, "end_s": 600, "summary": "Teaches hashing.", **extra}


def article(url: str = "https://docs.example.org/guide", **extra) -> dict:
    return {"type": "article", "url": url, "title": "Guide", "summary": "Explains it.", **extra}


def good() -> dict:
    return {
        "format": "curated-roadmap-v1", "title": "Data structures", "topics": ["Python"], "label": "curated by the author",
        "stages": [{"id": "one", "title": "Stage one", "outcome": "Explain lookups."},
                   {"id": "two", "title": "Stage two", "outcome": "Explain indexes."}],
        "modules": [{"id": "dicts", "title": "Dictionaries", "stage": "one"}, {"id": "indexes", "title": "Indexes", "stage": "two"}],
        "concepts": [concept("dicts.use", "dicts", "Using a dictionary", resources=[video()]),
                     concept("dicts.hash", "dicts", "Hash tables", prerequisites=["dicts.use"], resources=[article()]),
                     concept("idx.tree", "indexes", "Tree indexes", prerequisites=["dicts.hash"], note="A short note.")],
    }


def facts(**extra) -> checks.VideoFacts:
    return checks.VideoFacts(**{"title": "Hashing explained", "channel": "Some Channel", "duration_s": 900,
                                "chapters": ((0, "Intro"), (60, "Hashing"), (600, "Collisions")), **extra})


def check(data: dict, *, found: dict | None = None, links: dict | None = None) -> checks.Report:
    """All the checks as the script runs them, with every video known and every link answering 200 unless said otherwise."""
    report = checks.Report()
    roadmap = checks.read_roadmap(data, report)
    checks.check_private(data, TERMS, report)
    checks.check_structure(roadmap, report)
    checks.check_videos(roadmap, {VID: facts(), OTHER: facts()} if found is None else found, report)
    answers = {url: checks.LinkResult(status=200, final_url=url) for url in checks.links_to_open(roadmap)}
    checks.check_links(roadmap, {**answers, **(links or {})}, ["udemy.com", "coursera.org"], report)
    return report


def has(findings: list, words: str, where: str | None = None) -> bool:
    return any(words in f.problem and (where is None or f.where == where) and f.fix for f in findings)


def broken(change) -> dict:
    data = good()
    change(data)
    return data


def test_a_good_file_has_no_findings():
    report = check(good())
    assert (report.must, report.check, report.notes) == ([], [], [])


# ---------- shape ----------

def test_invalid_json_says_where():
    report = checks.Report()
    assert checks.load_json('{"title": "x",}', report) is None
    assert has(report.must, "line 1")


def test_a_json_list_is_not_a_roadmap():
    report = checks.Report()
    assert checks.load_json("[1]", report) is None
    assert has(report.must, "not a JSON object")


def test_a_repeated_key_is_reported():
    report = checks.Report()
    checks.load_json('{"id": "a", "title": "x", "title": "y"}', report)
    assert has(report.must, "'title' appears twice")


@pytest.mark.parametrize("change, words", [
    (lambda d: d["concepts"][0].pop("description"), "'description' is missing"),
    (lambda d: d["concepts"][0].update(difficulty=3), "'difficulty' is not a field"),
    (lambda d: d["concepts"][0].update(why_next="x" * 301), "longer than 300"),
    (lambda d: d["concepts"][0].update(note="x" * 1001), "longer than 1000"),
    (lambda d: d["concepts"][0].update(level="expert"), "'level' must be"),
    (lambda d: d["concepts"][0].update(priority="high"), "'priority' must be"),
    (lambda d: d["concepts"][0].update(rank="1"), "'rank'"),
    (lambda d: d["concepts"][0].update(rank=0), "'rank'"),
    (lambda d: d["concepts"][0]["resources"][0].update(start_s=60.0), "'start_s' is not a whole number"),
    (lambda d: d["concepts"][0]["resources"][0].update(youtube_id="short"), "11-character"),
    (lambda d: d["concepts"][0]["resources"][0].pop("channel"), "'channel' is missing"),
    (lambda d: d["concepts"][0]["resources"].append({"type": "book"}), "'type' must be 'video' or 'article'"),
    (lambda d: d["concepts"][0].update(practice=[{"type": "task", "title": "t", "instructions": "i"}]), "'minutes' is missing"),
])
def test_shape_mistakes_are_named_on_their_concept(change, words):
    assert has(check(broken(change)).must, words, "dicts.use")


def test_header_and_stage_project_mistakes():
    assert has(check(broken(lambda d: d.update(format="v0"))).must, "'format' must be")
    project = {"type": "task", "title": "t", "instructions": "i", "minutes": 5}
    assert has(check(broken(lambda d: d["stages"][0].update(project=project))).must, "has type 'task'", "stage one")


def test_one_mistake_does_not_hide_another():
    data = good()
    data["concepts"][0]["level"] = "expert"
    data["concepts"][0]["prerequisites"] = ["nothing.here"]
    report = check(data)
    assert has(report.must, "'level'") and has(report.must, "'nothing.here' does not exist")


# ---------- structure and order ----------

@pytest.mark.parametrize("key, words", [("concepts", "two concepts"), ("modules", "two modules"), ("stages", "two stages")])
def test_repeated_ids(key, words):
    assert has(check(broken(lambda d: d[key].append(copy.deepcopy(d[key][-1])))).must, words)


def test_size_limits():
    def grow(d):
        d["modules"] += [{"id": f"m{i}", "title": f"M{i}", "stage": "two"} for i in range(200)]
        d["concepts"] += [concept(f"c{i}", f"m{i % 200}", f"C{i}", note="n") for i in range(800)]
    report = check(broken(grow))
    assert has(report.must, "202 modules, the limit is 200") and has(report.must, "803 concepts, the limit is 800")


def test_references_to_modules_and_stages():
    assert has(check(broken(lambda d: d["modules"][0].update(stage="nine"))).must, "'nine', which is not in 'stages'")
    assert has(check(broken(lambda d: d["concepts"][0].update(module="nine"))).must, "'nine', which is not in 'modules'", "dicts.use")


def test_empty_module_and_empty_stage():
    assert has(check(broken(lambda d: d["modules"].append({"id": "empty", "title": "E", "stage": "two"}))).must, "has no concepts")
    stage = {"id": "three", "title": "Later", "outcome": "x"}
    assert has(check(broken(lambda d: d["stages"].append(stage))).must, "has no modules", "stage three")
    partial = check(broken(lambda d: (d["stages"].append(stage), d.update(partial=True))))
    assert not partial.must and has(partial.notes, "no modules in this partial file")


def test_modules_out_of_stage_order():
    report = check(broken(lambda d: d["modules"].reverse()))
    assert has(report.must, "comes after a module of a later stage", "module dicts")


def test_missing_prerequisite_in_a_whole_file_is_an_error():
    report = check(broken(lambda d: d["concepts"][0].update(prerequisites=["python.basics"])))
    assert has(report.must, "'python.basics' does not exist", "dicts.use")


def test_missing_prerequisite_in_a_partial_file_is_a_note():
    report = check(broken(lambda d: (d.update(partial=True), d["concepts"][0].update(prerequisites=["python.basics"]))))
    assert not report.must and not report.check
    assert has(report.notes, "'python.basics' is not in this file", "dicts.use")


def test_a_likely_typo_in_a_partial_file_is_listed():
    report = check(broken(lambda d: (d.update(partial=True), d["concepts"][1].update(prerequisites=["dicts.usee"]))))
    assert not report.must and has(report.check, "'dicts.use' looks like it", "dicts.hash")


def test_self_reference_and_missing_related():
    assert has(check(broken(lambda d: d["concepts"][0].update(prerequisites=["dicts.use"]))).must, "its own prerequisite")
    related = [{"concept": "nope", "kind": "uses"}]
    assert has(check(broken(lambda d: d["concepts"][0].update(related=related))).must, "related concept 'nope' does not exist")


def test_prerequisite_in_a_later_module():
    report = check(broken(lambda d: d["concepts"][0].update(prerequisites=["idx.tree"])))
    assert has(report.must, "in the later module 'indexes'", "dicts.use")


def test_every_circle_is_reported():
    def two_circles(d):
        d["concepts"] += [concept("a", "indexes", "A", prerequisites=["b"], note="n"), concept("b", "indexes", "B", prerequisites=["a"], note="n")]
        d["concepts"][0]["prerequisites"] = ["dicts.hash"]
    report = check(broken(two_circles))
    assert sum("go in a circle" in f.problem for f in report.must) == 2


def test_repeated_title_and_rank_are_listed():
    def repeat(d):
        d["concepts"][1].update(title="using a  Dictionary", rank=1)
        d["concepts"][0]["rank"] = 1
    report = check(broken(repeat))
    assert has(report.check, "same title as 'dicts.use'") and has(report.check, "has rank 1")


def test_a_concept_with_nothing_is_listed():
    report = check(broken(lambda d: d["concepts"][2].pop("note")))
    assert not report.must and has(report.check, "no video, article or note", "idx.tree")


# ---------- resource rules ----------

@pytest.mark.parametrize("resources, words", [
    ([video(end_s=None)], "only one of start_s and end_s"),
    ([video(start_s=600, end_s=60)], "is not before end_s"),
    ([video(), video(youtube_id=OTHER)], "2 primary videos"),
    ([video(), video(youtube_id=OTHER, role="follow_up"), video(role="follow_up", start_s=600, end_s=900)], "2 follow-up videos"),
    ([video(role="follow_up")], "no primary"),
    ([video(), video(role="follow_up", start_s=500, end_s=900)], "repeats part of the primary"),
])
def test_resource_rules(resources, words):
    assert has(check(broken(lambda d: d["concepts"][0].update(resources=resources))).must, words, "dicts.use")


def test_a_long_follow_up_is_allowed():
    resources = [video(), video(youtube_id=OTHER, role="follow_up", start_s=60, end_s=900, timestamps_checked=True)]
    report = check(broken(lambda d: d["concepts"][0].update(resources=resources)), found={VID: facts(), OTHER: facts(chapters=())})
    assert not report.must and not report.check


# ---------- videos ----------

@pytest.mark.parametrize("found, words", [
    ({}, "no video with id"),
    ({VID: facts(privacy="unlisted")}, "unlisted, not public"),
    ({VID: facts(upload_status="rejected")}, "cannot be played"),
    ({VID: facts(live="upcoming")}, "live or upcoming"),
    ({VID: facts(blocked_in_india=True)}, "blocked in India"),
    ({VID: facts(title="A cooking show")}, "is a different video"),
    ({VID: facts(duration_s=500, chapters=())}, "past the end"),
    ({VID: facts(chapters=((0, "Intro"), (120, "Hashing"), (600, "Collisions")))}, "start_s 60 matches no chapter mark"),
])
def test_video_errors(found, words):
    assert has(check(good(), found=found).must, words, "dicts.use")


@pytest.mark.parametrize("found, words", [
    ({VID: facts(age_restricted=True)}, "age-restricted"),
    ({VID: facts(title="Hashing explained (2024)")}, "copy YouTube's title" ),
    ({VID: facts(channel="Another Channel")}, "on the channel 'Another Channel'"),
    ({VID: facts(chapters=())}, "no chapter marks"),
])
def test_videos_to_look_at(found, words):
    report = check(good(), found=found)
    assert not report.must
    assert any(words in f.problem + f.fix for f in report.check)


def test_title_capitals_and_spaces_are_ignored_and_chapter_times_have_two_seconds_of_play():
    report = check(broken(lambda d: d["concepts"][0]["resources"][0].update(start_s=62, end_s=598)),
                   found={VID: facts(title="HASHING  Explained")})
    assert not report.must and not report.check


def test_a_played_stretch_without_chapters_passes():
    report = check(broken(lambda d: d["concepts"][0]["resources"][0].update(timestamps_checked=True)), found={VID: facts(chapters=())})
    assert not report.check


@pytest.mark.parametrize("times, words", [
    ({"start_s": 0, "end_s": 3700}, "the stretch 0:00-1:01:40 is 1:01:40, over 60 minutes"),
    ({"start_s": None, "end_s": None}, "the whole video is 2:00:00, over 60 minutes"),
])
def test_over_an_hour_is_listed(times, words):
    report = check(broken(lambda d: d["concepts"][0]["resources"][0].update(timestamps_checked=True, **times)),
                   found={VID: facts(duration_s=7200, chapters=())})
    assert not report.must and has(report.check, words, "dicts.use")


def test_a_short_stretch_of_a_long_video_is_not_listed():
    assert not check(good(), found={VID: facts(duration_s=20_000)}).check


def test_videos_are_listed_as_unchecked_when_youtube_cannot_be_asked():
    report = checks.Report()
    checks.check_videos(checks.read_roadmap(good(), report), None, report, "quota used up")
    assert has(report.check, "was NOT checked: quota used up", "dicts.use")


# ---------- links ----------

URL = "https://docs.example.org/guide"


@pytest.mark.parametrize("answer, words", [
    (checks.LinkResult(status=404), "page not found (404)"),
    (checks.LinkResult(status=410), "page not found (410)"),
    (checks.LinkResult(error="no_site"), "no such site"),
])
def test_dead_links_must_be_fixed(answer, words):
    assert has(check(good(), links={URL: answer}).must, words, "dicts.hash")


@pytest.mark.parametrize("answer, words", [
    (checks.LinkResult(status=403), "answered 403"),
    (checks.LinkResult(status=429), "answered 429"),
    (checks.LinkResult(status=503), "answered 503"),
    (checks.LinkResult(error="timeout"), "did not answer (timeout)"),
    (checks.LinkResult(status=200, final_url="https://parked.example.com/"), "leads to a home page"),
])
def test_links_to_look_at(answer, words):
    report = check(good(), links={URL: answer})
    assert not report.must and has(report.check, words, "dicts.hash")


@pytest.mark.parametrize("url, words", [
    ("http://docs.example.org/guide", "is not https"),
    ("https://127.0.0.1/x", "not a public web address"),
    ("https://localhost/x", "not a public web address"),
    ("https://www.youtube.com/watch?v=aaaaaaaaaaa", "listed as an article"),
])
def test_addresses_that_are_refused_without_being_opened(url, words):
    data = broken(lambda d: d["concepts"][1].update(resources=[article(url)]))
    assert checks.links_to_open(checks.read_roadmap(data, checks.Report())) == []
    assert has(check(data).must, words, "dicts.hash")


def test_a_course_site_is_listed_not_rejected():
    report = check(broken(lambda d: d["concepts"][1].update(resources=[article("https://www.coursera.org/learn/x")])))
    assert not report.must and has(report.check, "course site", "dicts.hash")


def test_practice_and_project_links_are_opened_too():
    def add(d):
        d["stages"][0]["project"] = {"type": "project", "title": "p", "instructions": "i", "minutes": 60, "url": "https://example.org/p"}
        d["concepts"][0]["practice"] = [{"type": "task", "title": "t", "instructions": "i", "minutes": 5, "url": "https://example.org/t"}]
    report = check(broken(add), links={"https://example.org/p": checks.LinkResult(status=404), "https://example.org/t": checks.LinkResult(status=404)})
    assert {f.where for f in report.must} == {"stage one", "dicts.use"}


def test_no_internet_does_not_call_every_site_dead():
    data = broken(lambda d: d["concepts"][1].update(resources=[article(f"https://s{i}.example.org/p") for i in range(3)]))
    down = {f"https://s{i}.example.org/p": checks.LinkResult(error="no_site") for i in range(3)}
    report = check(data, links=down)
    assert not report.must and has(report.check, "no site could be reached")


def test_opening_links():
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gone.example.org":
            raise httpx.ConnectError("no name") from socket.gaierror(11001, "getaddrinfo failed")
        if request.url.host == "slow.example.org":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(404 if request.url.path == "/missing" else 200)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await open_links(["https://gone.example.org/a", "https://slow.example.org/a", "https://ok.example.org/missing",
                                     "https://ok.example.org/page"], client, pause_s=0)

    results = list(asyncio.run(run()).values())
    assert [(r.status, r.error) for r in results] == [(None, "no_site"), (None, "timeout"), (404, None), (200, None)]


def test_only_a_link_that_did_not_answer_is_asked_a_second_time():
    asked: list[tuple[str, float]] = []

    def answer(request):
        asked.append((request.url.path, request.extensions["timeout"]["read"]))
        first = sum(path == request.url.path for path, _ in asked) == 1
        if request.url.path == "/flaky" and first:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(503 if request.url.path == "/busy" else 200)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer), timeout=15) as client:
            return await open_links([f"https://ok.example.org/{p}" for p in ("flaky", "busy", "fine")], client, pause_s=0)

    results = list(asyncio.run(run()).values())
    assert [(r.status, r.error) for r in results] == [(200, None), (503, None), (200, None)]
    assert sorted(asked) == [("/busy", 15), ("/fine", 15), ("/flaky", 15), ("/flaky", 45)]


# ---------- sources ----------

def test_sources_and_their_note_are_accepted():
    data = broken(lambda d: d.update(sources=[{"title": "Syllabus", "url": URL}], sources_note="Built from the syllabus."))
    report = check(data)
    assert (report.must, report.check) == ([], [])
    assert [s.title for s in checks.read_roadmap(data, checks.Report()).sources] == ["Syllabus"]


@pytest.mark.parametrize("change, words", [
    (lambda d: d.update(sources=[{"title": "Syllabus"}]), "source 1: the field 'url' is missing"),
    (lambda d: d.update(sources=[{"title": "S", "url": URL, "year": 2026}]), "'year' is not a field"),
    (lambda d: d.update(sources="a link"), "'sources'"),
    (lambda d: d.update(sources_note="x" * 501), "longer than 500"),
    (lambda d: d.update(sources=[{"title": "S", "url": "http://example.org/s"}]), "is not https"),
    (lambda d: d.update(sources=[{"title": "S", "url": "https://youtu.be/aaaaaaaaaaa"}]), "listed as a source"),
    (lambda d: d.update(sources_note="Notes by Jane."), 'contains "Jane"'),
])
def test_source_mistakes(change, words):
    assert has(check(broken(change)).must, words, "(file)")


def test_source_links_are_opened_like_articles():
    add = lambda d: d.update(sources=[{"title": "Old", "url": "https://example.org/old"}, {"title": "Course", "url": "https://udemy.com/c"}])
    report = check(broken(add), links={"https://example.org/old": checks.LinkResult(status=404)})
    assert has(report.must, "page not found (404)", "(file)") and has(report.check, "course site", "(file)")


# ---------- private details ----------

@pytest.mark.parametrize("text, words", [
    ("Written by jane for practice.", 'contains "Jane"'),
    ("Covered in MY  THESIS.", 'contains "my thesis"'),
    ("Needed for Plan 9 later.", 'contains "Plan 9"'),
    ("Mail someone@example.com today.", "email address"),
    ("Call +91 98765 43210.", "phone number"),
    ("Call 9876543210.", "phone number"),
    ("Call (555) 123-4567.", "phone number"),
])
def test_private_details_must_be_removed(text, words):
    assert has(check(broken(lambda d: d["concepts"][2].update(note=text))).must, words, "idx.tree")


def test_private_details_are_searched_everywhere():
    assert has(check(broken(lambda d: d.update(label="by Jane"))).must, 'contains "Jane"', "(file)")
    assert has(check(broken(lambda d: d["stages"][0].update(outcome="Help Jane."))).must, 'contains "Jane"', "stage one")


def test_ordinary_numbers_and_words_are_not_private():
    text = "4294967296 keys, 1,000,000 rows, 2024-2025, Plan 90, Janet. See https://example.org/9876543210"
    assert not check(broken(lambda d: d["concepts"][2].update(note=text))).must


# ---------- hours ----------

def test_hours_are_video_time_once_plus_practice():
    data = good()
    data["concepts"][0]["resources"] = [video(start_s=0, end_s=600)]
    data["concepts"][1]["resources"] = [video(start_s=300, end_s=900), article()]           # overlaps the first by 300 s
    data["concepts"][1]["practice"] = [{"type": "task", "title": "t", "instructions": "i", "minutes": 30}]
    data["stages"][0]["project"] = {"type": "project", "title": "p", "instructions": "i", "minutes": 60}
    data["stages"][0]["author_hours"] = 5
    roadmap = checks.read_roadmap(data, checks.Report())
    first, total = checks.hours(roadmap, {VID: facts()})[0], checks.hours(roadmap, {VID: facts()})[-1]
    assert (first.video_minutes, first.practice_minutes, first.articles, first.author_hours) == (15, 90, 1, 5)
    assert total.total_hours == pytest.approx(105 / 60)
    text = script.render_report(script.Result(checks.Report(), roadmap, [first]), "f.json", list_fine=False)
    assert "article reading not counted" in text and "author's estimate, including reading and revision: 5 h" in text


# ---------- the script ----------

def test_files_are_read_only_from_the_private_folder(tmp_path):
    repo, folder = tmp_path / "repo", tmp_path / "private" / "roadmap"
    repo.mkdir(), folder.mkdir(parents=True)
    (repo / "r.json").write_text("{}")
    (tmp_path / "r.json").write_text("{}")
    (folder / "r.json").write_text("{}")
    assert script.locate("r.json", folder, repo) == (folder / "r.json").resolve()
    with pytest.raises(script.Refused, match="inside the public repo"):
        script.locate(str(repo / "r.json"), folder, repo)
    with pytest.raises(script.Refused, match="Only files in"):
        script.locate(str(tmp_path / "r.json"), folder, repo)
    with pytest.raises(script.Refused, match="No such file"):
        script.locate("other.json", folder, repo)


def test_the_check_refuses_without_the_list_of_private_terms(tmp_path):
    with pytest.raises(script.Refused):
        script.private_terms(tmp_path)
    (tmp_path / script.TERMS_NAME).write_text("# names\nJane\n\nmy thesis\n", encoding="utf-8")
    assert script.private_terms(tmp_path) == ["Jane", "my thesis"]


def test_youtube_answers_become_facts():
    item = {"id": VID, "snippet": {"title": "T", "channelTitle": "C", "description": "0:00 A\n1:00 B\n2:00 C"},
            "contentDetails": {"duration": "PT5M", "regionRestriction": {"blocked": ["IN"]},
                               "contentRating": {"ytRating": "ytAgeRestricted"}},
            "status": {"privacyStatus": "unlisted", "uploadStatus": "processed"}}
    got = script.facts_from(item)
    assert (got.duration_s, got.chapters[1], got.privacy, got.blocked_in_india, got.age_restricted) == (300, (60, "B"), "unlisted", True, True)
    assert str(got.chapters[1][0]) == "60"                  # whole seconds, so the suggested times can be copied into the file


def test_a_whole_run_spends_only_youtube_units_and_writes_both_files(tmp_path):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.googleapis.com":
            assert "status" in request.url.params["part"]
            return httpx.Response(200, json={"items": []})                      # the video does not exist
        return httpx.Response(200)

    ledger = MemoryLedger()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await script.run_check(json.dumps(good()), TERMS, youtube=YouTubeClient("key", ledger, client), links=client)

    result = asyncio.run(run())
    assert ledger.amounts == {"youtube_units": 1}
    path = tmp_path / "r.json"
    report_path, must_path = script.write_outputs(path, result)
    assert "no video with id" in must_path.read_text(encoding="utf-8")
    report = report_path.read_text(encoding="utf-8")
    assert "1 must fix, 0 to check by hand, 2 concepts fine" in report and "dicts.hash | Hash tables | no problem found" in report


# ---------- links on sites that block scripts, and things confirmed by hand ----------

BLOCKED = "https://leetcode.com/problems/two-sum/"


def _run(text_data: dict, *, confirmed=frozenset(), answer=403, ignored=()):
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200 if request.url.host == "docs.example.org" else answer)))
    youtube = _FakeVideos()
    return asyncio.run(script.run_check(json.dumps(text_data), TERMS, youtube=youtube, links=client, confirmed=confirmed, ignored=ignored))


class _FakeVideos:
    async def video_items(self, ids, parts):
        return [{"id": i, "snippet": {"title": "Hash tables explained", "channelTitle": "Some Channel", "description": ""},
                 "contentDetails": {"duration": "PT20M"}, "status": {"privacyStatus": "public"}} for i in ids]


def _with_blocked_link() -> dict:
    data = good()
    data["concepts"][0]["practice"] = [{"type": "exercise", "title": "Two sum", "instructions": "Solve it.", "minutes": 20, "url": BLOCKED}]
    return data


@pytest.mark.parametrize("url", ["https://leetcode.com/problems/a/", "https://someone.medium.com/a-story", "https://www.geeksforgeeks.org/a/"])
@pytest.mark.parametrize("answer", [checks.LinkResult(status=403), checks.LinkResult(error="timeout")])
def test_a_site_that_blocks_scripts_goes_to_its_own_list(url, answer):
    data = broken(lambda d: d["concepts"][0].update(practice=[{"type": "exercise", "title": "Try", "instructions": "Do.", "minutes": 5, "url": url}]))
    report = check(data, links={url: answer})
    assert [f.problem for f in report.blocked] == [url] and not has(report.check, url) and not report.must


def test_a_missing_page_on_such_a_site_must_still_be_fixed():
    report = check(_with_blocked_link(), links={BLOCKED: checks.LinkResult(status=404)})
    assert has(report.must, "page not found") and not report.blocked


def test_the_report_lists_each_blocked_link_once_and_its_keys_can_be_read_back():
    data = _with_blocked_link()
    data["concepts"][1]["practice"] = list(data["concepts"][0]["practice"])
    result = _run(data)
    text = script.render_report(result, "x.json", list_fine=False)
    assert "1 links on sites that block scripts" in text and text.count(BLOCKED) == 1
    assert f"- {BLOCKED} | " in text
    keys, others = script.keys_in_report(text)
    assert f"link {BLOCKED}" in keys and others == 0


def test_what_is_confirmed_is_not_listed_again():
    data = _with_blocked_link()
    data["concepts"][0]["resources"][0].update(timestamps_checked=False)
    before = _run(data)
    keys, _ = script.keys_in_report(script.render_report(before, "x.json", list_fine=False))
    assert any(k.startswith(f"video {VID} ") for k in keys) and f"link {BLOCKED}" in keys
    after = _run(data, confirmed=frozenset(keys))
    assert not after.report.check and not after.report.blocked and after.report.skipped == set(keys)
    assert f"not listed again: {len(keys)}" in script.render_report(after, "x.json", list_fine=False)


def test_confirming_never_hides_a_problem_that_must_be_fixed():
    result = _run(_with_blocked_link(), answer=404, confirmed=frozenset({f"link {BLOCKED}"}))
    assert has(result.report.must, "page not found")


def test_a_bad_line_in_the_confirmed_file_is_listed(tmp_path):
    (tmp_path / "hand-checked.txt").write_text("# note\nlink https://a.example.org/x\nvideo abc 1 2\n", encoding="utf-8")
    keys, ignored = script.read_confirmed(tmp_path)
    assert keys == {"link https://a.example.org/x"} and ignored == ["video abc 1 2"]
    assert has(_run(good(), ignored=tuple(ignored)).report.check, "not understood")


@pytest.mark.parametrize("args,key", [
    ([BLOCKED], f"link {BLOCKED}"), ([VID, "60", "600"], f"video {VID} 60 600"), ([VID, "1:00", "1:02:03"], f"video {VID} 60 3723"),
    ([VID, "whole"], f"video {VID} whole"),
])
def test_the_confirm_command_reads_one_item(args, key):
    assert script.confirm_key(args) == key


@pytest.mark.parametrize("args", [[], ["not-a-link"], ["short", "1", "2"], [VID, "soon", "2"], [VID, "1"]])
def test_the_confirm_command_refuses_what_it_cannot_read(args):
    with pytest.raises(script.Refused):
        script.confirm_key(args)


def test_confirming_adds_to_the_file_once(tmp_path):
    report = tmp_path / "x.report.txt"
    report.write_text(f"Check\n\nMUST FIX (1)\n- a | b | c | fix: d\n\nCHECK BY HAND (2)\n- a | t | p | fix: f | confirm: video {VID} whole\n"
                      f"- a | t | same title | fix: rename\n\nSITES THAT BLOCK SCRIPTS (1): open each once in your browser\n- {BLOCKED} | a\n\n"
                      "FINE (0 concepts)\n- a | b | link https://not.example.org/ | fix: nothing to do\n", encoding="utf-8")
    assert script._confirm("--confirm-report", ["x.report.txt"], tmp_path) == 0
    assert script._confirm("--confirm", [BLOCKED], tmp_path) == 0
    saved = (tmp_path / "hand-checked.txt").read_text(encoding="utf-8").splitlines()
    assert saved[1:] == [f"video {VID} whole", f"link {BLOCKED}"] and saved[0].startswith("#")
