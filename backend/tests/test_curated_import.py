"""
test_curated_import.py - importing a curated roadmap, everything that needs no database: the rows built from a file, what an import would change,
several files as one roadmap, the low-view list, the command line, and the lock against agents.

The SQL itself (ticks kept, concepts hidden, going back) is proved on the real database, rolled back, by `python -m scripts.smoke_curated_db`.
No network and no database here.
"""
import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.algorithms import curated_check as checks
from app.algorithms.curated_plan import NOTE_TITLE, build_desired, compare
from app.api import access
from app.db import curated_repo, repo
from app.ingestion.ledger import MemoryLedger
from app.ingestion.youtube import YouTubeClient
from scripts import import_roadmap as script
from tests import fakes_curated as fakes


def desired(data: dict):
    return build_desired(data, fakes.videos(data))


def by_slug(plan) -> dict:
    return {c["slug"]: c for c in plan.concepts}


def stored(plan) -> tuple[set, set, set]:
    """(shown, hidden, modules) as the database would hold them after this import."""
    return {c["slug"] for c in plan.concepts}, set(), {m["slug"] for m in plan.modules}


# ---------- the rows built from a file ----------

def test_resources_are_videos_then_articles_then_the_note():
    data = fakes.roadmap(1, 1)
    first = data["concepts"][0]
    first["resources"] = [{"type": "article", "url": "https://www.docs.example.org/x", "title": "Page", "summary": "S."},
                          {**first["resources"][0], "role": "follow_up", "youtube_id": fakes.video_id(2)}, first["resources"][0]]
    first["note"] = "Remember this."
    items = by_slug(desired(data))["c1"]["resources"]
    assert [(i["kind"], i.get("role")) for i in items] == [("curated_video", "primary"), ("curated_video", "follow_up"), ("article", None), ("note", None)]
    assert items[2]["domain"] == "docs.example.org" and items[3]["title"] == NOTE_TITLE and items[3]["summary"] == "Remember this."
    assert not {"score", "coverage", "clarity"} & set(items[0])                       # nothing is judged, so nothing is invented


def test_a_video_without_times_is_watched_whole_with_youtubes_length_and_title():
    data = fakes.roadmap(1, 1)
    video = data["concepts"][0]["resources"][0]
    del video["start_s"], video["end_s"]
    facts = {fakes.video_id(1): {"title": "The real title", "channel": "Real channel", "duration_s": 1234}}
    item = build_desired(data, facts).concepts[0]["resources"][0]
    assert (item["start_s"], item["end_s"], item["whole"], item["title"], item["channel"]) == (0, 1234, True, "The real title", "Real channel")


def test_edges_skip_concepts_that_are_not_in_the_files():
    data = fakes.roadmap(1, 2, partial=True)
    data["concepts"][0]["prerequisites"] = ["from.another.stage"]
    data["concepts"][0]["related"] = [{"concept": "c2", "kind": "uses"}, {"concept": "elsewhere", "kind": "part_of"}]
    assert desired(data).edges == [("c1", "c2", "uses"), ("c1", "c2", "prerequisite")]


def test_inside_a_module_the_files_order_wins_over_rank_level_and_weight():
    data = fakes.roadmap(1, 1)
    data["concepts"] = [
        fakes.concept(1, "one-m1", id="kneading", title="Kneading", rank=90, weight=0.1),
        fakes.concept(2, "one-m1", id="proofing", title="Proofing", rank=12, weight=0.9),
        fakes.concept(3, "one-m1", id="yeast", title="What yeast does", level="foundation", rank=1, weight=1.0),
    ]
    assert desired(data).order == ["kneading", "proofing", "yeast"]


def test_a_prerequisite_listed_later_still_comes_first():
    data = fakes.roadmap(1, 1)
    data["concepts"] = [fakes.concept(1, "one-m1", prerequisites=["c3"]), fakes.concept(2, "one-m1"), fakes.concept(3, "one-m1")]
    assert desired(data).order == ["c2", "c3", "c1"]                                  # c1 waits; the others keep the file's order


def test_modules_keep_their_own_order_whatever_the_file_lists_first():
    data = fakes.roadmap(2, 1)
    data["concepts"] = [fakes.concept(1, "one-m2", rank=1), fakes.concept(2, "one-m1", rank=2)]
    assert desired(data).order == ["c2", "c1"]


# ---------- what an import would change ----------

def test_the_first_import_adds_everything():
    changes = compare(None, desired(fakes.roadmap()), (), (), ())
    assert changes.added == ["c1", "c2", "c3", "c4"] and changes.modules_added == ["one-m1", "one-m2"] and not changes.hidden


def test_the_same_file_again_changes_nothing():
    plan = desired(fakes.roadmap())
    assert compare(plan, desired(fakes.roadmap()), *stored(plan)).empty


def test_changes_are_named_by_concept_id():
    old = fakes.roadmap()
    new = fakes.roadmap()
    new["concepts"][0]["title"] = "A better title"
    new["concepts"][1]["prerequisites"] = []
    del new["concepts"][3]                                                            # c4 gone
    new["concepts"].append(fakes.concept(9, "one-m2"))
    new["label"] = "Another label"
    before = desired(old)
    changes = compare(before, desired(new), *stored(before))
    assert changes.changed == {"c1": ["title"], "c2": ["prerequisites"]}
    assert (changes.added, changes.hidden, changes.restored, changes.roadmap) == (["c9"], ["c4"], [], ["label"])


def test_a_hidden_concept_that_returns_is_brought_back_not_added():
    plan = desired(fakes.roadmap())
    changes = compare(None, plan, {"c1", "c2", "c3"}, {"c4"}, {"one-m1", "one-m2"})
    assert changes.restored == ["c4"] and not changes.added


def test_a_module_that_loses_every_concept_is_hidden():
    before = desired(fakes.roadmap())
    changes = compare(before, desired(fakes.roadmap(1, 2)), *stored(before))
    assert changes.modules_hidden == ["one-m2"] and changes.hidden == ["c3", "c4"]


# ---------- several files as one roadmap ----------

def two_stages() -> list[tuple[str, dict]]:
    first = fakes.roadmap(1, 2, stage="one", first=1, partial=True)
    second = fakes.roadmap(1, 2, stage="two", first=3, partial=True)
    second["concepts"][0]["prerequisites"] = ["c2"]                                    # needs a concept of the other file
    for data, hours in ((first, 10), (second, 25)):
        data["author_hours"] = hours
        data["sources"] = [{"title": "Syllabus", "url": "https://example.org/syllabus"}]
    return [("stage-01.json", first), ("stage-02.json", second)]


def merged(parts):
    report = checks.Report()
    data, origins = checks.merge_files(parts, report)
    roadmap = checks.read_roadmap(data, report)
    checks.check_structure(roadmap, report)
    return data, origins, report


def test_two_files_become_one_roadmap():
    data, origins, report = merged(two_stages())
    assert not report.must and not report.check
    assert [s["id"] for s in data["stages"]] == ["one", "two"] and len(data["concepts"]) == 4
    assert data["author_hours"] == 35 and len(data["sources"]) == 1 and data["partial"] is True
    assert origins["c3"] == "stage-02.json" and origins["module one-m1"] == "stage-01.json"
    assert ("c2", "c3", "prerequisite") in desired(data).edges                         # the link across files exists now


@pytest.mark.parametrize("change, words", [
    (lambda a, b: b.update(title="Another roadmap"), "'title' differs from stage-01.json"),
    (lambda a, b: b["concepts"][0].update(id="c1"), "two concepts have the id 'c1'"),
    (lambda a, b: b["stages"].append({"id": "one", "title": "Changed", "outcome": "x"}), "describes the stage 'one' differently"),
    (lambda a, b: b.pop("concepts"), "stage-02.json: 'concepts' is missing or empty"),
    (lambda a, b: b.update(extra=1), "stage-02.json: 'extra' is not a field"),
])
def test_files_that_do_not_fit_together(change, words):
    parts = two_stages()
    change(parts[0][1], parts[1][1])
    assert any(words in f.problem for f in merged(parts)[2].must)


def test_files_with_different_labels_are_listed_and_the_first_is_used():
    parts = two_stages()
    parts[1][1]["label"] = "Something else"
    data, _, report = merged(parts)
    assert data["label"] == "Curated roadmap" and "'label' is 'Something else'" in report.check[0].problem


# ---------- the low-view list, through the whole check ----------

VIEWS = {fakes.video_id(1): "4999", fakes.video_id(2): "5000", fakes.video_id(3): "12", fakes.video_id(4): None}


def run(source, confirmed=frozenset()):
    def answer(request: httpx.Request) -> httpx.Response:
        if "googleapis" not in request.url.host:
            return httpx.Response(200)
        assert "statistics" in request.url.params["part"]
        items = []
        for vid in request.url.params["id"].split(","):
            number = int(vid[3:])
            item = {"id": vid, "snippet": {"title": f"Video {number}", "channelTitle": "Made-up channel"},
                    "contentDetails": {"duration": "PT15M"}, "status": {"privacyStatus": "public"}}
            if VIEWS.get(vid):
                item["statistics"] = {"viewCount": VIEWS[vid]}
            items.append(item)
        return httpx.Response(200, json={"items": items})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            ledger = MemoryLedger()
            result = await script.run_check(source, ["Nobody"], youtube=YouTubeClient("key", ledger, client), links=client, confirmed=confirmed)
            return result, ledger

    return asyncio.run(go())


def test_videos_under_5000_views_are_listed_to_check_by_hand():
    result, ledger = run(json.dumps(fakes.roadmap()))
    listed = [(f.where, f.key) for f in result.report.check if "views" in f.problem]
    assert listed == [("c1", f"views {fakes.video_id(1)}"), ("c3", f"views {fakes.video_id(3)}")]        # 5,000 and "no number" are not
    assert any("4,999 views" in f.problem for f in result.report.check)
    assert [(v.views, v.topics) for v in result.low_views] == [(12, ("Concept 3",)), (4999, ("Concept 1",))]
    assert not result.report.must and asyncio.run(ledger.used("youtube_units")) == 1              # the same single call as before


def test_a_video_used_twice_is_one_line_and_a_confirmed_one_is_gone():
    data = fakes.roadmap()
    data["concepts"][1]["resources"] = [{**data["concepts"][0]["resources"][0], "start_s": 600, "end_s": 700}]
    result, _ = run(json.dumps(data), confirmed=frozenset({f"views {fakes.video_id(3)}"}))
    assert [(v.youtube_id, v.topics) for v in result.low_views] == [(fakes.video_id(1), ("Concept 1", "Concept 2"))]
    text = script.render_low_views(result)
    assert "4,999 views | Video 1 | Made-up channel | used for: Concept 1; Concept 2" in text


def test_the_check_of_two_files_says_which_file():
    parts = two_stages()
    result, _ = run([(name, json.dumps(data)) for name, data in parts])
    assert not result.report.must and len(result.roadmap.concepts) == 4
    assert "(in stage-02.json)" in script.render_report(result, "both", list_fine=False)


def test_a_broken_file_among_several_is_named():
    result, _ = run([("a.json", json.dumps(fakes.roadmap())), ("b.json", "{")])
    assert result.roadmap is None and result.report.must[0].problem.startswith("b.json: not valid JSON")


# ---------- the command ----------

def test_the_views_confirmation_is_read():
    assert script.confirm_key([fakes.video_id(1), "views"]) == f"views {fakes.video_id(1)}"


def test_the_command_line():
    options, names = script.parse(["stage-*.json", "--import", "--owner", "a@example.com"])
    assert names == ["stage-*.json"] and options["import"] and options["owner"] == "a@example.com" and not options["back"]
    assert script.parse(["--owner"]) == (None, []) and script.parse(["a.json", "--force"]) == (None, [])


def test_files_are_expanded_and_sorted_by_name(tmp_path):
    for name in ("stage-02.json", "stage-01.json", "other.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    assert [p.name for p in script.locate_all(["stage-*.json"], tmp_path)] == ["stage-01.json", "stage-02.json"]
    assert [p.name for p in script.locate_all(["stage-02.json", "stage-01.json", "stage-02.json"], tmp_path)] == ["stage-01.json", "stage-02.json"]
    with pytest.raises(script.Refused):
        script.locate_all(["nothing-*.json"], tmp_path)


def test_the_number_in_a_file_name_counts_as_a_number(tmp_path):
    for name in ("stage-10-ten.json", "stage-9-nine.json", "stage-08-eight.json", "stage-1-one.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    assert [p.name for p in script.locate_all(["stage-*.json"], tmp_path)] == ["stage-1-one.json", "stage-08-eight.json", "stage-9-nine.json",
                                                                              "stage-10-ten.json"]


def test_a_stage_added_later_goes_between_its_neighbours(tmp_path):
    for number in (7, 8, 9):
        data = fakes.roadmap(1, 2, stage=f"s{number}", first=number * 10, partial=True)
        (tmp_path / f"stage-{number:02d}.json").write_text(json.dumps(data), encoding="utf-8")

    def plan_of(*names):
        data, _, report = merged([(p.name, json.loads(p.read_text(encoding="utf-8"))) for p in script.locate_all(list(names), tmp_path)])
        assert not report.must
        return desired(data)

    before = plan_of("stage-09.json", "stage-07.json")                                  # the order they are typed in does not matter
    after = plan_of("stage-09.json", "stage-07.json", "stage-08.json")
    assert [s["id"] for s in before.plan["stages"]] == ["s7", "s9"] and [s["id"] for s in after.plan["stages"]] == ["s7", "s8", "s9"]
    assert [(m["stage"], m["position"]) for m in after.modules] == [("s7", 1), ("s8", 2), ("s9", 3)]
    changes = compare(before, after, *stored(before))
    assert (changes.added, changes.hidden, changes.changed) == (["c80", "c81"], [], {})      # concepts keep their ids, so ticks stay


def test_nothing_is_written_when_youtube_did_not_answer():
    result, _ = run(json.dumps(fakes.roadmap()))
    assert script.version_file(result, ["a.json"])["videos"][fakes.video_id(1)] == {"title": "Video 1", "channel": "Made-up channel", "duration_s": 900}
    result.facts = None
    with pytest.raises(script.Refused):
        script.version_file(result, ["a.json"])


def test_the_preview_always_lists_everything_it_would_hide():
    old = fakes.roadmap(1, 30)
    new = fakes.roadmap(1, 1)
    before = desired(old)
    state = curated_repo.State(roadmap_id="r", version=1, file=fakes.file_of(old), visible=stored(before)[0], modules=stored(before)[2])
    changes = compare(before, desired(new), state.visible, state.removed, state.modules)
    text = script.render_preview(desired(new), changes, state, "note", full=False)
    assert "hide 29" in text and all(f"c{n} | Concept {n}" in text for n in range(2, 31))


def test_the_roadmap_to_update_is_never_guessed(monkeypatch):
    async def two(_):
        return [("id-1", "First"), ("id-2", "Second")]
    monkeypatch.setattr(curated_repo, "curated_roadmaps", two)
    assert asyncio.run(script.choose_target(None, "Second", None, False)) == "id-2"
    assert asyncio.run(script.choose_target(None, "Third", None, True)) is None
    with pytest.raises(script.Refused):
        asyncio.run(script.choose_target(None, "Third", None, False))


class _NoDatabase:
    """Stands in for a session and its transaction; the repository calls are replaced."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def begin(self):
        return self


@pytest.mark.parametrize("stored_version, offered", [(0, False), (1, True)])
def test_undo_is_offered_only_when_there_is_an_earlier_version(monkeypatch, capsys, tmp_path, stored_version, offered):
    wanted = desired(fakes.roadmap())
    state = curated_repo.State(roadmap_id="r" if stored_version else None, version=stored_version)

    async def answer(value):
        return value

    monkeypatch.setattr(curated_repo, "is_ready", lambda *_: answer(True))
    monkeypatch.setattr(script, "choose_target", lambda *_: answer(state.roadmap_id))
    monkeypatch.setattr(curated_repo, "preview", lambda *_: answer((state, compare(None, wanted, (), (), ()))))
    monkeypatch.setattr(curated_repo, "audience", lambda *_: answer(curated_repo.Audience("r", "T", False, 1, 1, 0)))
    monkeypatch.setattr(curated_repo, "user_id_for_email", lambda *_: answer("u"))
    monkeypatch.setattr(curated_repo, "apply_import", lambda *_, **kw: answer(("r", kw["seen_version"] + 1)))
    monkeypatch.setattr(script, "_agreed", lambda _: True)
    asyncio.run(script.import_step(_NoDatabase, wanted, {}, write=True, roadmap_id=None, new=False, owner="owner@example.com",
                                   preview_path=tmp_path / "p.txt"))
    said = capsys.readouterr().out
    assert f"version {stored_version + 1}." in said
    assert ("--back" in said) is offered and ("no earlier version" in said) is not offered


def test_no_terminal_means_no(monkeypatch):
    def closed(_):
        raise EOFError
    monkeypatch.setattr("builtins.input", closed)
    assert script._agreed("? ") is False


# ---------- the lock ----------

def test_no_agent_runs_on_a_curated_roadmap(monkeypatch):
    async def curated(*_):
        return repo.RoadmapAccess(is_owner=True, is_sample=False, is_curated=True)
    monkeypatch.setattr(repo, "roadmap_access", curated)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(access.require_writable(None, uuid4(), str(uuid4())))
    assert refused.value.status_code == 403
