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
    assert s.calls[0][0].startswith("delete from modules")        # re-saving replaces the old rows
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


def test_create_roadmap_and_job_never_sees_a_key():
    s = FakeSession()
    rid, jid = asyncio.run(repo.create_roadmap_and_job(s, str(uuid4()), Intake(topics=["RAG", "LLMs"])))
    assert s.inserted("roadmaps")[0]["title"] == "RAG, LLMs" and s.inserted("jobs")[0]["rid"] == str(rid)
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
