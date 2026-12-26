"""
test_repo.py - repo.py builds the right rows, with a fake session (no database, no network).

The real SQL is checked by the live end-to-end run; here we check what our own code decides:
ids line up (edges and path steps point at the right concepts), the study order is saved as given,
repeated edges are dropped, partial saves leave missing details empty, and job updates touch only
the fields that were given.
"""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.agents.architect import ArchitectProgress
from app.db import repo
from app.schemas.graph import Concept, ConceptDetail, ConceptGraph, ConceptOutline, Edge, Module, OutlineConcept
from app.schemas.profile import Intake


class FakeResult:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class FakeSession:
    """Records every (sql, params) pair; returns `row` for selects."""

    def __init__(self, row=None):
        self.calls: list[tuple[str, object]] = []
        self.row = row

    async def execute(self, statement, params=None):
        self.calls.append((" ".join(str(statement).split()), params))
        return FakeResult(self.row)

    def inserted(self, table):
        return [p for sql, p in self.calls if sql.startswith(f"insert into {table}")]


def _graph() -> ConceptGraph:
    def concept(slug, module):
        return Concept(slug=slug, title=slug, module=module, level="core", description="d", why_it_matters="w",
                       relates_to_summary="r", key_terms=["k"], est_minutes=30, market_weight=0.5)

    return ConceptGraph(
        modules=[Module(slug="m1", title="One"), Module(slug="m2", title="Two")],
        concepts=[concept("a", "m1"), concept("b", "m1"), concept("c", "m2")],
        edges=[Edge(source="a", target="b", kind="prerequisite"), Edge(source="a", target="b", kind="prerequisite"),
               Edge(source="b", target="c", kind="prerequisite")],
    )


def test_save_graph_links_ids_and_keeps_the_given_order():
    s = FakeSession()
    asyncio.run(repo.save_graph(s, uuid4(), _graph(), ["c", "a", "b"]))
    assert s.calls[0][0].startswith("select exists")              # first: is there anything that must not be deleted?
    assert s.calls[1][0].startswith("delete from modules")        # re-saving replaces the old rows
    modules, concepts = s.inserted("modules")[0], s.inserted("concepts")[0]
    assert [m["pos"] for m in modules] == [1, 2]
    by_slug = {c["slug"]: c for c in concepts}
    assert by_slug["a"]["mid"] == modules[0]["id"] and by_slug["c"]["mid"] == modules[1]["id"]
    edges = s.inserted("concept_edges")[0]
    assert len(edges) == 2                                         # the repeated a->b edge is dropped
    assert {(e["s"], e["t"]) for e in edges} == {(by_slug["a"]["id"], by_slug["b"]["id"]), (by_slug["b"]["id"], by_slug["c"]["id"])}
    steps = s.inserted("path_steps")[0]
    assert [(p["pos"], p["cid"]) for p in steps] == [(1, by_slug["c"]["id"]), (2, by_slug["a"]["id"]), (3, by_slug["b"]["id"])]


def test_save_partial_leaves_unfinished_concepts_without_details():
    outline = ConceptOutline(
        modules=[Module(slug="m", title="M")],
        concepts=[OutlineConcept(slug=x, title=x, module="m", level="core", summary="s", est_minutes=30) for x in "ab"],
        edges=[Edge(source="a", target="b", kind="prerequisite")],
    )
    done = ConceptDetail(slug="a", description="desc", why_it_matters="w", relates_to_summary="r", key_terms=["t"])
    s = FakeSession()
    asyncio.run(repo.save_partial(s, uuid4(), ArchitectProgress(outline=outline, details={"a": done})))
    rows = {c["slug"]: c for c in s.inserted("concepts")[0]}
    assert rows["a"]["description"] == "desc" and rows["b"]["description"] == ""
    assert [p["pos"] for p in s.inserted("path_steps")[0]] == [1, 2]


@pytest.mark.parametrize("save", [
    lambda s: repo.save_graph(s, uuid4(), _graph(), ["c", "a", "b"]),
    lambda s: repo.save_partial(s, uuid4(), ArchitectProgress(outline=_outline(), details={})),
])
def test_a_roadmap_with_prepared_work_is_never_replaced(save):
    s = FakeSession(row=(True,))                                  # the database says: videos, a built path or a tick exist
    with pytest.raises(repo.RoadmapHasWork):
        asyncio.run(save(s))
    assert len(s.calls) == 1 and s.calls[0][0].startswith("select exists")     # nothing was deleted or written


def test_create_roadmap_and_job_saves_the_whole_intake():
    s = FakeSession()
    intake = Intake(topics=["RAG", "LLMs"], target_role="ML engineer", weekly_hours=12)
    rid, jid = asyncio.run(repo.create_roadmap_and_job(s, str(uuid4()), intake))
    assert s.inserted("roadmaps")[0]["title"] == "RAG, LLMs" and s.inserted("jobs")[0]["rid"] == str(rid)
    assert Intake.model_validate_json(s.inserted("roadmaps")[0]["intake"]) == intake
    assert "'planning'" in s.calls[0][0] and "'queued'" in s.calls[1][0]


def test_update_job_sets_only_given_fields():
    s = FakeSession()
    asyncio.run(repo.update_job(s, uuid4(), stage="architect"))
    sql, params = s.calls[0]
    assert "stage = :stage" in sql and "status" not in sql and "error" not in sql and params["stage"] == "architect"
    s = FakeSession()
    asyncio.run(repo.update_job(s, uuid4(), error=None))          # None is a real value: clear the error
    assert "error = :error" in s.calls[0][0] and s.calls[0][1]["error"] is None


def test_error_text_round_trip_and_get_job():
    assert repo.split_error(repo.format_error("quota_exhausted", "resets in about 11 h")) == ("quota_exhausted", "resets in about 11 h")
    assert repo.split_error("something odd happened") == ("other", "something odd happened")
    assert repo.split_error(None) == (None, None)
    now, jid, rid = datetime.now(timezone.utc), uuid4(), uuid4()
    row = {"id": jid, "roadmap_id": rid, "kind": "generate", "status": "failed", "stage": "architect",
           "counts": '{"concepts": 3}', "error": "deadline: too slow", "created_at": now, "updated_at": now}
    job = asyncio.run(repo.get_job(FakeSession(row), jid, str(uuid4())))
    assert (job.error_kind, job.error, job.counts) == ("deadline", "too slow", {"concepts": 3})
    assert asyncio.run(repo.get_job(FakeSession(None), jid, str(uuid4()))) is None


class QueueSession:
    """Returns the next prepared result for each execute() call, in order."""

    def __init__(self, *results):
        self.results = list(results)

    async def execute(self, statement, params=None):
        return self.results.pop(0)


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def first(self):
        return self.rows[0] if self.rows else None

    def mappings(self):
        return self

    def all(self):
        return self.rows


def test_has_active_job():
    assert asyncio.run(repo.has_active_job(QueueSession(Rows([(1,)])), uuid4())) is True
    assert asyncio.run(repo.has_active_job(QueueSession(Rows([])), uuid4())) is False


def test_save_outline_stores_the_whole_outline_as_json():
    outline = _outline()
    s = FakeSession()
    asyncio.run(repo.save_outline(s, uuid4(), outline))
    sql, params = s.calls[0]
    assert sql.startswith("update roadmaps set outline") and ConceptOutline.model_validate_json(params["o"]) == outline


def _outline() -> ConceptOutline:
    return ConceptOutline(
        modules=[Module(slug="m", title="M")],
        concepts=[OutlineConcept(slug=x, title=x.upper(), module="m", level="core", summary=f"Summary of {x}.", est_minutes=30)
                  for x in "ab"],
        edges=[Edge(source="a", target="b", kind="prerequisite")],
    )


def test_partial_save_leaves_every_column_with_its_normal_meaning():
    done = ConceptDetail(slug="a", description="d", why_it_matters="w", relates_to_summary="r", key_terms=["t"])
    writer = FakeSession()
    asyncio.run(repo.save_partial(writer, uuid4(), ArchitectProgress(outline=_outline(), details={"a": done})))
    stored = {c["slug"]: c for c in writer.inserted("concepts")[0]}
    assert stored["b"]["description"] == "" and stored["b"]["rel"] == ""      # no outline summary parked here
    assert stored["a"]["rel"] == "r"


def test_resume_state_reads_the_saved_outline_and_finished_details():
    outline = _outline()
    session = QueueSession(
        Rows([('{"topics": ["RAG"], "target_role": "ML engineer"}', outline.model_dump_json(), "{}")]),   # asyncpg gives jsonb as text
        Rows([]),                                                                                    # no learner profile saved
        Rows([{"slug": "a", "description": "desc", "why_it_matters": "w", "relates_to_summary": "r",
               "key_terms": ["t"], "interview_questions": "[]"}]),                                   # only finished concepts are selected
    )
    state = asyncio.run(repo.load_resume_state(session, uuid4(), "u"))
    assert state.intake.target_role == "ML engineer" and state.profile is None
    assert state.progress.outline == outline                                  # real module slug and summaries survive
    assert set(state.progress.details) == {"a"} and state.progress.details["a"].key_terms == ["t"]


def test_resume_state_without_intake_or_outline():
    session = QueueSession(Rows([("{}", "{}", "{}")]), Rows([]))
    state = asyncio.run(repo.load_resume_state(session, uuid4(), "u"))
    assert state.intake is None and state.profile is None and state.progress is None and state.plan == {}
    assert asyncio.run(repo.load_resume_state(QueueSession(Rows([])), uuid4(), "u")) is None   # not this user's
