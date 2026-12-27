"""
test_subject_cores.py - subject cores: the file's checks, publishing and withdrawing, matching names, overlap, copying, making. All faked: no
network, no database, no model. The copy's SQL on real tables is proven by scripts/smoke_cores_db.py on a local copy.
"""
import ast
import asyncio
import copy
import json
import re
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.algorithms import core_check, core_make, core_match
from app.algorithms.core_copy import Earlier, build_copy, shared_topics
from app.api import nodes, roadmaps
from app.db import core_repo
from app.db.session import get_session
from app.ingestion.embedder import FakeEmbedder
from app.llm import gateway
from app.main import app as whole_app
from app.pipeline import core_planner
from app.schemas.cores import CoreFile, Recipe
from app.settings import get_settings
from scripts import subject_core
from scripts.import_roadmap import Refused, locate
from tests.authkit import act_as_owner
from tests.fakes_cores import VIDEO, alpha, beta, concept
from tests.fakes_planner import FakeModel

BACKEND = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 27)
TERMS = ["Zebedee"]


def read(data: dict) -> CoreFile:
    core, problems = core_check.read(json.dumps(data))
    assert core is not None, problems
    return core


def problems(data: dict) -> str:
    return "\n".join(core_check.problems(read(data), must_share=0.4, private_terms=TERMS))


# ---------------------------------------------------------------- a fake field_maps table

class Store:
    """Just enough of the database for core_repo's publish and withdraw: the field_maps table."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if sql.startswith("select pg_advisory_xact_lock"):
            return []
        if sql.startswith("select map from field_maps"):
            found = [m for m in self.rows.values() if params["s"] in (None, m["subject"])]
            return [(m,) for m in sorted(found, key=lambda m: (m["subject"], m["version"]))]
        if sql.startswith("insert into field_maps"):
            assert params["k"] not in self.rows                     # a version is never rewritten
            self.rows[params["k"]] = json.loads(params["m"])
            return []
        if sql.startswith("update field_maps set map = jsonb_set(map, '{state}'"):
            self.rows[params["k"]]["state"] = "withdrawn"
            return []
        raise AssertionError(f"unexpected SQL: {sql}")


def publish(store: Store, data: dict, similarity=None) -> int:
    return asyncio.run(core_repo.publish(store, read(data), similarity=similarity or {}, private_terms=TERMS, today=TODAY))


# ---------------------------------------------------------------- the file's checks

def test_a_good_core_has_no_problem():
    assert problems(alpha()) == "" and problems(beta()) == ""


@pytest.mark.parametrize("text", ["not json {", "[]", json.dumps({**alpha(), "format": "something-else"}),
                                  json.dumps({**alpha(), "extra": 1}), json.dumps({**alpha(), "stability": "sometimes"}),
                                  json.dumps({k: v for k, v in alpha().items() if k != "concepts"})])
def test_a_file_that_is_not_a_core_is_refused(text):
    core, found = core_check.read(text)
    assert core is None and found


def _change(path: str, value):
    """A copy of `alpha` with one thing wrong."""
    data = alpha()
    target = data
    *parts, last = path.split(".")
    for part in parts:
        target = target[int(part)] if part.isdigit() else target[part]
    target[int(last) if last.isdigit() else last] = value
    return data


@pytest.mark.parametrize("data,expected", [
    (_change("concepts.1.id", "one"), "Repeated topic ids"),
    (_change("concepts.1.title", "quorble"), "Repeated topic titles"),
    (_change("concepts.1.prerequisites", ["elsewhere"]), "not in this core"),
    (_change("concepts.0.prerequisites", ["three"]), "go in a circle"),
    (_change("concepts.1.priority", "must"), "are must-know"),
    (_change("concepts.2.questions", []), "no interview question"),
    (_change("videos", {}), "missing from 'videos'"),
    (_change("concepts.0.resources.0.end_s", 9000), "not inside the video"),
    (_change("concepts.0.resources.0.end_s", None), "both a start and an end"),
    (_change("concepts.1.resources.0.url", "ftp://example.org"), "must start with https"),
    (_change("concepts.2.module", "nowhere"), "unknown module"),
    (_change("accepted_names", ["Something else"]), "is not one of the accepted names"),
    (_change("accepted_names", ["Zeta Alpha", "zeta alphas"]), "the same once compared"),
    (_change("concepts.0.why_it_matters", "It is named in 8 of 9 postings."), "speaks of a role"),
    (_change("concepts.0.why_it_matters", "It is on roadmap.sh."), "speaks of a role"),
    (_change("concepts.0.why_next", "This stage starts here."), "speaks of a role"),
    (_change("concepts.0.description", "Zebedee wrote this."), "must not be in a public file"),
    (_change("outcome", "Mail me at someone@example.com."), "email address"),
])
def test_a_broken_core_is_refused_and_never_stored(data, expected):
    assert expected in problems(data)
    store = Store()
    with pytest.raises(core_repo.CoreRefused, match=re.escape(expected)):
        publish(store, data)
    assert store.rows == {}


def test_the_word_for_an_index_entry_is_only_a_warning():
    data = _change("concepts.0.key_terms", ["posting list"])
    assert problems(data) == "" and any("posting" in w for w in core_check.warnings(read(data)))


def test_a_new_version_warns_about_topic_ids_that_are_gone():
    changed = alpha()
    changed["concepts"][2]["id"] = "renamed"
    assert any("['three']" in w for w in core_check.warnings(read(changed), read(alpha())))


# ---------------------------------------------------------------- publishing and withdrawing

def test_publishing_adds_versions_and_withdrawing_goes_back():
    store = Store()
    assert publish(store, alpha()) == 1 and publish(store, alpha()) == 2
    assert store.rows["ztest-alpha/2"]["check_again"] == "2027-12-27"                 # stable: 12 months
    assert publish(store, {**beta(), "stability": "fast"}) == 1 and store.rows["ztest-beta/1"]["check_again"] == "2027-06-27"
    current = lambda: {s: c.version for s, c in asyncio.run(core_repo.current_cores(store)).items()}
    assert asyncio.run(core_repo.withdraw(store, "ztest-alpha", 2)) == [2] and current() == {"ztest-alpha": 1, "ztest-beta": 1}
    assert asyncio.run(core_repo.withdraw(store, "ztest-alpha")) == [1] and current() == {"ztest-beta": 1}
    with pytest.raises(core_repo.CoreRefused):
        asyncio.run(core_repo.withdraw(store, "ztest-alpha"))
    assert publish(store, alpha()) == 3                                               # a number is never used twice


def test_a_name_belongs_to_one_core_only():
    store = Store()
    publish(store, alpha())
    with pytest.raises(core_repo.CoreRefused, match="already belong to the core 'ztest-alpha'"):
        publish(store, {**beta(), "accepted_names": ["Zeta Beta", "zeta ALPHA (the other one)"]})


def test_an_undecided_pair_stops_publishing_until_it_is_decided():
    store = Store()
    publish(store, alpha())
    undecided = {**beta(), "same_as": []}
    close = {("again", "ztest-alpha", "one"): 0.9}
    with pytest.raises(core_repo.CoreRefused, match="looks like 'Quorble'"):
        publish(store, undecided, close)
    kept = {**undecided, "kept_apart": [{"subject": "ztest-alpha", "topic": "again", "their_topic": "one"}]}
    assert publish(store, kept, close) == 1
    assert publish(store, beta(), close) == 2                                          # or decided as the same
    assert publish(store, alpha(), {("one", "ztest-beta", "again"): 0.9}) == 2         # and the decision holds the other way round


def test_equal_titles_are_listed_and_similarity_is_measured():
    core, other = read({**beta(), "same_as": []}), read(alpha())
    similarity = asyncio.run(core_planner.topic_similarity(core, [other], FakeEmbedder()))
    assert len(similarity) == 9 and all(-1.001 <= v <= 1.001 for v in similarity.values())
    twin = read(_change("concepts.0.title", "Quorble seen again"))
    found = core_match.overlap_candidates(core, [twin], {}, at=0.99)
    assert [(c.topic, c.their_topic) for c in found] == [("again", "one")]


# ---------------------------------------------------------------- only the script, and only from a file or a blank form

def _python_files(folder: str):
    return [p for p in (BACKEND / folder).rglob("*.py") if "__pycache__" not in p.parts]


def test_only_the_script_can_publish_and_only_the_subject_form_copies():
    for path in _python_files("app"):
        source = path.read_text(encoding="utf-8")
        if path.name != "core_repo.py":                       # publishing and withdrawing have no caller inside the app
            assert not re.search(r"core_repo\.(publish|withdraw)\b|insert into field_maps|update field_maps", source), path
        if path.name not in ("core_repo.py", "subjects.py"):
            assert "core_repo.copy_core" not in source, path
        if "api" in path.parts and path.name != "subjects.py":
            assert "core_repo" not in source and "subject_core" not in source, path
    assert not [p for p in whole_app.openapi()["paths"] if "core" in p]
    callers = sorted(p.name for p in _python_files("scripts") if "core_repo.publish(" in p.read_text(encoding="utf-8"))
    assert callers == ["smoke_cores_db.py", "subject_core.py"]          # the proof script: it refuses any database but one on this PC
    subjects_proof = (BACKEND / "scripts/smoke_subjects_db.py").read_text(encoding="utf-8")   # publishes through smoke_cores_db's helper
    assert "if url.host not in LOCAL:" in subjects_proof and "rollback_only(engine)" in subjects_proof
    proof = (BACKEND / "scripts/smoke_cores_db.py").read_text(encoding="utf-8")
    assert 'LOCAL = ("127.0.0.1", "localhost")' in proof and "if url.host not in LOCAL:" in proof and "rollback_only(engine)" in proof


def test_making_a_core_reads_no_roadmap():
    """A core is built from a file in the private folder or from the subject's name. None of the code that builds or publishes one reads a
    learner's tables."""
    learner_tables = re.compile(r"\b(from|join)\s+(roadmaps|concepts|modules|path_steps|learner_profiles|progress|projects|project_questions)\b")
    for name in ("app/algorithms/core_make.py", "app/pipeline/core_planner.py", "scripts/subject_core.py"):
        source = (BACKEND / name).read_text(encoding="utf-8")
        assert not learner_tables.search(source), name
        imported = [n.module or "" for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom)]
        imported += [f"{n.module}.{a.name}" for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) for a in n.names]
        assert not [m for m in imported if m in ("app.db.repo", "app.db.path_repo", "app.db.curated_repo", "app.db.project_repo")], name
    publishing = (BACKEND / "app/db/core_repo.py").read_text(encoding="utf-8").split("# ---------------------------------------------------------------- copying")[0]
    assert not learner_tables.search(publishing)


def test_core_files_are_read_from_the_private_folder_only(tmp_path):
    repo, private = tmp_path / "repo", tmp_path / "private"
    repo.mkdir()
    private.mkdir()
    (repo / "x.core.json").write_text("{}")
    with pytest.raises(Refused, match="public repo"):
        locate(str(repo / "x.core.json"), private, repo)
    assert subject_core.CORES_DIR.parts[-3:] == ("studygraph-private", "roadmap", "cores")
    assert not subject_core.CORES_DIR.resolve().is_relative_to(BACKEND.parent)


def test_a_core_has_no_place_for_a_roadmap_as_its_source():
    core, found = core_check.read(json.dumps(_change("origin.kind", "roadmap")))
    assert core is None and "origin.kind" in found[0]


# ---------------------------------------------------------------- names

CORES = [("rag", ["RAG", "Retrieval-augmented generation"]), ("os", ["Operating systems"]), ("dbms", ["DBMS"]), ("sql", ["SQL"])]


@pytest.mark.parametrize("asked,kind,subjects", [
    ("rag", "matched", ("rag",)), ("Retrieval Augmented Generation (RAG)", "matched", ("rag",)), ("operating system", "matched", ("os",)),
    ("Advanced SQL", "unsure", ("sql",)), ("DBMS and SQL", "unsure", ("dbms", "sql")), ("RAG with agents", "unsure", ("rag",)),
    ("NoSQL", "none", ()), ("Networks", "none", ()), ("", "none", ()),
])
def test_matching_names(asked, kind, subjects):
    assert core_match.match(asked, CORES) == core_match.Match(kind, subjects)


def test_close_meaning_is_only_ever_a_question():
    close = {"Operating systems": 0.99}
    assert core_match.match("OS internals", CORES, close, unsure_at=0.83) == core_match.Match("unsure", ("os",))
    assert core_match.match("OS internals", CORES, {"Operating systems": 0.82}, unsure_at=0.83).kind == "none"


def test_find_core_needs_the_switch(monkeypatch):
    store = Store()
    publish(store, alpha())
    monkeypatch.setattr(get_settings(), "subject_cores", False)
    assert asyncio.run(core_repo.find_core(store, "Zeta Alpha", FakeEmbedder())).kind == "none"
    with pytest.raises(core_repo.CoreRefused, match="not switched on"):
        asyncio.run(core_repo.copy_core(store, "user", "ztest-alpha"))
    monkeypatch.setattr(get_settings(), "subject_cores", True)
    assert asyncio.run(core_repo.find_core(store, "zeta alpha", FakeEmbedder())) == core_match.Match("matched", ("ztest-alpha",))


def test_the_switch_is_off_unless_set():
    assert type(get_settings()).model_fields["subject_cores"].default is False


# ---------------------------------------------------------------- copying

def test_a_copy_is_the_core_in_prerequisite_order():
    made = build_copy(read(alpha()), version=3, shared={}, titles_before={})
    assert [m["slug"] for m in made.modules] == ["ztest-alpha.first", "ztest-alpha.second"]
    assert [m["prepared"] for m in made.modules] == [True, False]
    assert [s["slug"] for s in made.steps] == ["ztest-alpha.one", "ztest-alpha.two", "ztest-alpha.three"]
    one, two, three = made.steps
    assert one["segments"] == [{"kind": "core", "subject": "ztest-alpha", "version": 3}] and one["built"] and not one["gap"]
    assert [i["kind"] for i in one["chosen"]] == ["curated_video", "note"] and one["chosen"][1]["source"] == "prepared"
    assert two["gap"] and two["built"] and [i["source"] for i in two["chosen"]] == ["prepared"]
    assert three == {"slug": "ztest-alpha.three", "segments": [], "chosen": [], "built": False, "gap": False, "why_next": ""}
    assert ("ztest-alpha.one", "ztest-alpha.two", "prerequisite") in made.edges and ("ztest-alpha.three", "ztest-alpha.one", "uses") in made.edges
    assert made.concepts[1]["relates_to"].endswith("Helps to know first: Binary trees.")


def test_a_copy_keeps_its_words_when_the_core_changes_later():
    data = alpha()
    made = build_copy(read(data), version=1, shared={}, titles_before={})
    before = copy.deepcopy(made)
    data["concepts"][0]["description"] = "Changed."
    build_copy(read(data), version=2, shared={}, titles_before={})
    assert made == before


def test_the_earlier_stage_keeps_a_shared_topic():
    first, second = read(alpha()), read(beta())
    present = {"ztest-alpha.one", "ztest-alpha.two", "ztest-alpha.three"}
    shared = shared_topics(second, [Earlier(first, {})], present)
    assert shared == {"again": "ztest-alpha.one"}
    made = build_copy(second, version=1, shared=shared, titles_before={core_match.name_key("Flimmet"): "ztest-alpha.two"})
    assert [c["slug"] for c in made.concepts] == ["ztest-beta.next", "ztest-beta.last"]
    assert ("ztest-alpha.one", "ztest-beta.next", "prerequisite") in made.edges
    assert ("ztest-alpha.two", "ztest-beta.next", "prerequisite") in made.edges                  # "helps to know first" became a link
    assert "Helps to know first" not in made.concepts[0]["relates_to"]
    # The other way round (the decision written in the earlier core), and through a stage that had itself skipped the topic.
    assert shared_topics(first, [Earlier(second, {})], {"ztest-beta.again"}) == {"one": "ztest-beta.again"}
    assert shared_topics(second, [Earlier(first, {"one": "older.one"})], {"older.one"}) == {"again": "older.one"}
    assert shared_topics(second, [], present) == {}                                              # with one core nothing is removed


def test_a_module_with_nothing_left_is_not_made():
    only = {**beta(), "modules": [{"id": "main", "title": "Main"}, {"id": "extra", "title": "Extra"}]}
    only["concepts"] = [concept("again", "extra", "Quorble seen again"), *beta()["concepts"][1:]]
    made = build_copy(read(only), version=1, shared={"again": "ztest-alpha.one"}, titles_before={})
    assert [m["slug"] for m in made.modules] == ["ztest-beta.main"]


@pytest.mark.parametrize("name", ["app/db/core_repo.py", "app/algorithms/core_copy.py", "app/algorithms/core_match.py"])
def test_copying_and_matching_can_not_call_a_model(name):
    source = (BACKEND / name).read_text(encoding="utf-8")
    imported = [(n.module or "") for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom)]
    assert not [m for m in imported if m.startswith(("app.llm", "app.agents", "app.pipeline", "app.ingestion.youtube", "app.search"))]


# ---------------------------------------------------------------- jobs leave prepared modules alone

@pytest.mark.parametrize("path,body", [("resolve", True), ("path", True), ("prepare", True), ("fill_gaps", True)])
def test_no_job_starts_for_a_prepared_module(monkeypatch, path, body):
    app = FastAPI()
    app.include_router(roadmaps.router)

    async def fake_session():
        yield object()

    async def yes(*args, **kwargs):
        return True

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    monkeypatch.setattr(roadmaps.repo, "module_exists", yes)
    monkeypatch.setattr(roadmaps.repo, "is_prepared_by_core", yes)
    r = TestClient(app).post(f"/roadmaps/{uuid4()}/{path}", json={"module_id": str(uuid4())}, headers={"X-LLM-Key": "k"})
    assert (r.status_code, r.json()["detail"]) == (409, "This is already prepared.")


def test_a_prepared_topic_is_not_searched_again(monkeypatch):
    app = FastAPI()
    app.include_router(nodes.router)

    async def fake_session():
        yield object()

    async def yes(*args, **kwargs):
        return True

    async def where(session, cid, uid):
        return (uuid4(), uuid4(), False)

    async def roadmap(session, cid):
        return uuid4()

    app.dependency_overrides[get_session] = fake_session
    act_as_owner(app, monkeypatch)
    monkeypatch.setattr(nodes.repo, "concept_location", where)
    monkeypatch.setattr(nodes.repo, "roadmap_of_concept", roadmap)
    monkeypatch.setattr(nodes.repo, "is_prepared_by_core", yes)
    r = TestClient(app).post(f"/nodes/{uuid4()}/regenerate", headers={"X-LLM-Key": "k"})
    assert r.status_code == 409


# ---------------------------------------------------------------- making

CURATED = {
    "stages": [{"id": "s", "title": "Stage title", "outcome": "You know it.", "project": None}],
    "modules": [{"id": "basics", "title": "Basics", "stage": "s"}, {"id": "other", "title": "Other", "stage": "s"}],
    "concepts": [
        {**concept("outside", "other", "Outside topic"), "resources": []},
        {**concept("kept", "basics", "Kept topic", priority="must", video=True), "why_it_matters": "It is in 8 of 9 postings.",
         "prerequisites": ["outside"], "related": [{"concept": "outside", "kind": "uses"}]},
        concept("second", "basics", "Second topic", prerequisites=["kept"]),
    ],
}


def recipe(**more) -> Recipe:
    return Recipe.model_validate({"from_curated": "file.json", "subject": "ztest-made", "title": "Zeta Made", "accepted_names": ["Zeta Made"],
                                  "covers": "Things.", "not_covered": "Other things.", "stability": "fast", "record": "Made up.",
                                  "modules": ["basics"], **more})


def test_a_core_cut_from_a_file_lists_every_change():
    videos = {VIDEO: {"title": "The real title", "channel": "Nobody", "duration_s": 600}}
    chosen = recipe(rewrite={"kept": {"why_it_matters": "Programs need it."}}, priority={"kept": "good"}, reasons={"kept": "postings"})
    built, changes = core_make.from_curated(CURATED, chosen, videos, "2026-12-27")
    core = read(built)
    assert [c.id for c in core.concepts] == ["kept", "second"] and core.videos[VIDEO].title == "The real title"
    kept = core.concepts[0]
    assert kept.prerequisites == [] and kept.helps_first == ["Outside topic"] and kept.related == [] and kept.priority == "good"
    listed = {(c.where, c.field): (c.before, c.after) for c in changes}
    assert listed[("kept", "why_it_matters")] == ("It is in 8 of 9 postings.", "Programs need it.")
    assert listed[("kept", "priority")] == ("must", "good")
    assert ("kept", "needs first (another subject)") in listed and ("kept", "related topics (another subject)") in listed
    assert CURATED["concepts"][1]["why_it_matters"] == "It is in 8 of 9 postings."                  # the file itself is not touched
    text = core_make.changes_markdown("Zeta Made", changes)
    assert "- before: It is in 8 of 9 postings." in text and "- after: Programs need it." in text


@pytest.mark.parametrize("bad", [dict(modules=["nope"]), dict(modules=[]), dict(priority={"outside": "must"}),
                                 dict(rewrite={"kept": {"id": "x"}})])
def test_a_recipe_that_names_what_is_not_there_is_refused(bad):
    with pytest.raises(core_make.MakeRefused):
        core_make.from_curated(CURATED, recipe(**bad), {VIDEO: {"title": "t", "channel": "c", "duration_s": 600}}, "2026-12-27")


def test_a_video_youtube_does_not_know_stops_the_cut():
    with pytest.raises(core_make.MakeRefused, match=VIDEO):
        core_make.from_curated(CURATED, recipe(), {}, "2026-12-27")


@pytest.mark.parametrize("planner", ["old", "new"])
def test_a_core_planned_from_a_blank_form(monkeypatch, planner):
    """With the fake model: the request holds the subject's name and nothing about any person."""
    model = FakeModel()
    monkeypatch.setattr(gateway, "_request", model.request)
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", {name: [0.0] * len(w) for name, w in gateway.BACKOFF_SECONDS.items()})
    saved: dict = {}
    graph, order, priorities, models = asyncio.run(core_planner.plan_subject(
        "Bicycle repair", planner=planner, provider="gemini", api_key="test-key", embedder=FakeEmbedder(), saved=saved, save=lambda _: None,
        must_share=0.4))
    assert order and set(priorities) == {c.slug for c in graph.concepts} and models and "profile" in saved and "market" in saved
    made = core_make.from_plan(recipe(from_curated="", plan_topic="Bicycle repair", planner=planner, modules=[]), graph, order, priorities,
                               today="2026-12-27", models=models)
    core = read(made)
    assert core.origin.kind == "blank_form" and len(core.concepts) == len(order) and core.videos == {}
    assert sum(c.priority == "must" for c in core.concepts) <= 0.4 * len(order) + 1
    assert "Bicycle repair" in model.requests[0]["user"] and '"background": ""' in model.requests[0]["user"]
    asked = len(model.requests)
    asyncio.run(core_planner.plan_subject("Bicycle repair", planner=planner, provider="gemini", api_key="test-key", embedder=FakeEmbedder(),
                                          saved=saved, save=lambda _: None, must_share=0.4))
    again = [r["step"] for r in model.requests[asked:]]
    assert "profile" not in again and "market" not in again                                     # saved steps are not asked twice
