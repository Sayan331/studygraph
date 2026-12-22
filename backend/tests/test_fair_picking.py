"""
test_fair_picking.py - the real resolver over a roadmap of several modules: what it buys, in any order of preparation.

Fakes: the database store, YouTube, the judge (a chunk teaches a concept when it names it) and the transcript provider, which pays through the same
cap check as the real ledger (tests/test_credit_recording.py: JobLedger).
"""
import asyncio

import pytest

from app.agents import channel_scout
from app.ingestion.embedder import FakeEmbedder
from app.ingestion.ledger import buying_for
from app.ingestion.transcripts import FixtureProvider
from app.pipeline import resolver
from app.pipeline.credit_guard import Spent
from app.pipeline.resolver import ConceptWork, Deps, ModulePlan, ModuleWork, resolve_module
from app.schemas.mapping import ChunkVerdict
from tests.fakes_resolve import FakeYouTube, MemoryResolveStore
from tests.test_credit_recording import JobLedger, JobRows
from tests.test_resolver import SEED, concept, transcript, video

TOPICS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliett", "kilo", "lima", "mike", "november",
          "oscar", "papa", "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whiskey", "xray"]


def words(t):
    return f"{t}aa {t}bb {t}cc"


class PaidProvider(FixtureProvider):
    def __init__(self, transcripts, ledger_of):
        super().__init__(transcripts)
        self.ledger_of = ledger_of

    async def fetch(self, youtube_id):
        await self.ledger_of().spend("supadata_credits", 1)
        return await super().fetch(youtube_id)


class Roadmap:
    """`sizes` modules; concept i has its own video v<i> (and nothing else teaches it)."""

    def __init__(self, sizes):
        topics = iter(TOPICS)
        self.modules = {}
        for n, size in enumerate(sizes):
            self.modules[f"m{n}"] = [ConceptWork(f"id-{t}", concept(f"rag.{t}", words(t), words(t))) for t in (next(topics) for _ in range(size))]
        names = [w.concept.slug.split(".")[1] for ws in self.modules.values() for w in ws]
        self.videos = [video(f"v{t}", words(t), words(t)) for t in names]
        self.store = MemoryResolveStore(None)
        self.store.chunk_vectors = {}
        self.store.plans = [ModulePlan(m, ws, len(ws)) for m, ws in self.modules.items()]
        self.rows, self.jobs, self.rebuilt = JobRows(), 0, []
        self.youtube = FakeYouTube(self.videos)
        self.provider = PaidProvider({v.youtube_id: transcript(v.title + ".") for v in self.videos}, lambda: self.ledger)

    @property
    def spent(self):
        return self.rows.total("r")

    def bought_for(self, module):
        return sum(c.get(f"credits_module:{module}", 0) for c in self.rows.counts.values())

    def prepare(self, module):
        self.jobs += 1
        job = str(self.jobs)
        self.rows.roadmap[job], self.rows.counts[job] = "r", {}
        self.ledger = JobLedger(self.rows, job)
        self.store.work = ModuleWork(topics=["RAG"], preferred_channels=[], concepts=self.modules[module])

        async def spent(module_id):
            return Spent(self.spent, self.bought_for(module_id))

        async def rebuild(module_id):
            self.rebuilt.append(module_id)

        deps = Deps(store=self.store, youtube=self.youtube, transcripts=self.provider, embedder=FakeEmbedder(), ledger=self.ledger,
                    provider="gemini", api_key="k", seeds=[SEED], spent=spent, rebuild=rebuild)
        counts = asyncio.run(resolve_module(deps, roadmap_id="r", user_id="u", module_id=module))
        next(p for p in self.store.plans if p.module_id == module).prepared = True
        return counts

    def mapped(self, module):
        return sum(1 for w in self.modules[module] if self.store.segments.get(w.id))


@pytest.fixture(autouse=True)
def judge(monkeypatch):
    async def fake(concept, chunks, *, provider, api_key):
        word = concept.title.split()[0]
        return {c.chunk_id: ChunkVerdict(ref="", coverage=3 if word in c.text else 0, depth="working", clarity=3,
                                         summary="Teaches it." if word in c.text else "") for c in chunks}, "fake"
    monkeypatch.setattr(resolver, "judge_chunks", fake)
    base = resolver.get_limits()
    wide = base.model_copy(update={"supadata": base.supadata.model_copy(update={"transcripts_per_user_per_day": 100, "transcripts_per_roadmap": 100}),
                                   "per_user": base.per_user.model_copy(update={"supadata_credits_per_cycle": 100}),
                                   "mapper": base.mapper.model_copy(update={"retrieve_top_chunks": 50, "max_chunks_to_judge": 50})})
    monkeypatch.setattr(resolver, "get_limits", lambda: wide)


SIZES = [4, 5, 3, 6]          # 18 concepts, 12 credits


@pytest.mark.parametrize("order", [["m0", "m1", "m2", "m3"], ["m3", "m2", "m1", "m0"]], ids=["in order", "in reverse"])
def test_every_module_gets_its_share_whatever_the_order(order):
    roadmap = Roadmap(SIZES)
    for module in order:
        roadmap.prepare(module)
    assert roadmap.spent == 12 == len(roadmap.provider.calls)
    for module, size in zip(roadmap.modules, SIZES):
        assert 2 <= roadmap.bought_for(module) <= -(-12 * size // 18) + 1, (order, module, roadmap.bought_for(module))
        assert roadmap.mapped(module) >= roadmap.bought_for(module)


def test_preparing_only_two_modules_holds_the_rest_of_the_credits_back():
    roadmap = Roadmap(SIZES)
    roadmap.prepare("m0")
    roadmap.prepare("m1")
    assert roadmap.bought_for("m0") == 3 and roadmap.bought_for("m1") == 4 and roadmap.spent == 7       # ceil(12*4/18), ceil(9*5/14)


def test_with_all_credits_spent_nothing_more_is_bought():
    roadmap = Roadmap(SIZES)
    roadmap.rows.roadmap["old"], roadmap.rows.counts["old"] = "r", {"credits_used": 12}
    counts = roadmap.prepare("m0")
    assert roadmap.provider.calls == [] and counts["transcript_budget"] == 0 and counts["concepts_gap"] == 4 and roadmap.spent == 12


def test_credits_a_module_did_not_need_go_to_the_modules_prepared_later():
    roadmap = Roadmap([2, 6, 6])
    roadmap.prepare("m0")                                        # its share is 2 (ceil 12*2/14); it uses them
    roadmap.prepare("m1")
    assert roadmap.bought_for("m1") == 5                          # ceil(10*6/12)
    roadmap.prepare("m2")
    assert roadmap.bought_for("m2") == 5 and roadmap.spent == 12  # the last module takes all that is left


def test_a_module_the_library_already_covers_buys_nothing():
    roadmap = Roadmap([3, 3])
    roadmap.prepare("m0")
    bought = roadmap.spent
    calls = len(roadmap.provider.calls)
    counts = roadmap.prepare("m0")
    assert len(roadmap.provider.calls) == calls and roadmap.spent == bought and counts["concepts_gap"] == 0


def test_buying_stops_as_soon_as_no_concept_is_left_without_a_video():
    roadmap = Roadmap([2])
    counts = roadmap.prepare("m0")
    assert roadmap.spent == 2 and counts["transcript_budget"] == 12 and counts["concepts_gap"] == 0


def test_when_the_judge_rejects_a_video_the_next_one_is_tried():
    roadmap = Roadmap([1])
    word = words("alpha")
    roadmap.youtube.videos.insert(0, video("decoy", word, word))
    roadmap.youtube.videos[0] = roadmap.youtube.videos[0].model_copy(update={"duration_s": 300})          # shorter: tried first on a tie
    roadmap.provider.transcripts["decoy"] = transcript("nothing about it here.")
    counts = roadmap.prepare("m0")
    assert roadmap.provider.calls == ["decoy", "valpha"] and counts["concepts_gap"] == 0


def test_a_prepared_module_that_listed_a_newly_bought_video_is_mapped_and_rebuilt(monkeypatch):
    base = channel_scout.get_limits()                             # one video about two topics is only half about each
    loose = base.model_copy(update={"scout": base.scout.model_copy(update={"min_similarity": 0.5})})
    monkeypatch.setattr(channel_scout, "get_limits", lambda: loose)
    roadmap = Roadmap([1, 1])
    shared = f"{words('alpha')} {words('bravo')}"
    roadmap.youtube.videos[:] = [video("both", shared, shared)]
    for plan in roadmap.store.plans:
        plan.prepared = plan.module_id == "m0"                    # m0 was prepared earlier and found nothing
    roadmap.provider.transcripts = {"both": transcript(f"{words('alpha')} and {words('bravo')}.")}
    roadmap.prepare("m1")
    assert roadmap.rebuilt == ["m0"] and roadmap.mapped("m0") == 1 and roadmap.spent == 1


def test_a_module_stopped_while_buying_is_not_marked_as_resolved():
    roadmap = Roadmap([2])

    async def broken(youtube_id):
        raise RuntimeError("stopped")
    roadmap.provider.fetch = broken
    with pytest.raises(RuntimeError):
        roadmap.prepare("m0")
    assert roadmap.store.segments == {}                           # no concept was written as a gap, so a retry resolves it again
