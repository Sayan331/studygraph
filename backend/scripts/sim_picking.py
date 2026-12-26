"""
sim_picking.py - replay the choice of videos on a real roadmap's concepts, without spending anything (local development tool).

Why this file exists: how many concepts get a video depends on which transcripts are bought, and a real run costs credits. This runs the
real resolver (scout, share, choice of video, caps) against the real catalogue in the database, with:
  - candidates computed by the local embedder (no YouTube units),
  - a fake transcript provider (no Supadata credits) and an empty transcript cache,
  - no judge (no LLM): a concept is "reached" when one of its candidate videos has been bought.
So the figures compare picking rules with each other; real coverage is lower, because the judge rejects some videos.
IT COUNTS PURCHASES, NOT RELEVANCE: any candidate video that is bought "reaches" its concept. A change that adds more candidates, relevant or
not, therefore raises the figure. Never use it to compare different sets of candidate videos; replay those against stored judge results.
The database is read in read-only transactions. The figures move when the catalogue of videos changes.

Cases: every module prepared, over many module orders; and only the first two modules.

Variants (`--over N`, simulation only, not part of the application): a module may buy up to N more than its share when the next video
covers at least 2 of its own concepts that have no video, still leaving one credit for each other module not yet prepared.

Run from backend/:
  python -m scripts.sim_picking                      # the sample roadmap, the current rule (0) and variants 1 2 3
  python -m scripts.sim_picking --over 0 --old REV   # also replay the resolver as it was at git revision REV
"""
import argparse
import asyncio
import random
import statistics
import subprocess
import types

from sqlalchemy import text

from app.agents.channel_scout import scout as real_scout
from app.db import repo, resources_repo as rr
from app.db.session import SessionLocal, engine
from app.ingestion.channels import load_seed_channels
from app.ingestion.ledger import BudgetExceeded, MemoryLedger, current_module
from app.pipeline import resolver
from app.pipeline.credit_guard import Spent
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.resolve_store import DbResolveStore
from app.schemas.resources import TranscriptSegment
from tests.fakes_resolve import MemoryResolveStore

SAMPLE = "b03300fa-df93-4e8b-ae31-86a673012a23"


async def load(roadmap_id: str) -> dict:
    async with SessionLocal() as s:
        await s.execute(text("set transaction read only"))
        origin = (await s.execute(text("select to_jsonb(r)->>'origin' from roadmaps r where id = cast(:r as uuid)"), {"r": roadmap_id})).scalar()
        if origin == "curated":                             # hand-written: no agent's choices to replay
            raise SystemExit("This roadmap was written by hand: there is no video choosing to replay.")
        user_id = str((await s.execute(text("select user_id from roadmaps where id = cast(:r as uuid)"), {"r": roadmap_id})).scalar())
        topics, intake = (await s.execute(text("select topics, intake from roadmaps where id = cast(:r as uuid)"), {"r": roadmap_id})).one()
        catalog = await rr.load_catalog(s, [c.channel_id for c in load_seed_channels()], 100_000)
        vectors = await rr.known_vectors(s, [v.youtube_id for videos in catalog.values() for v in videos])
    plans = await DbResolveStore(SessionLocal).load_plans(roadmap_id, user_id)
    async with SessionLocal() as s:
        assert [p.module_id for p in plans] == await repo.module_ids(s, roadmap_id, user_id)
    preferred = (repo._json(intake) or {}).get("preferred_channels", [])
    return {"topics": list(topics), "preferred": preferred, "plans": plans, "catalog": catalog, "vectors": vectors}


class Candidates:
    """The real scout, computed once per (concept, catalogue): similarity does not change between module orders."""

    def __init__(self) -> None:
        self.memo: dict = {}

    async def __call__(self, concepts, catalog, embedder, preferred_ids=None, known_vectors=None, limits=None):
        key = frozenset(v.youtube_id for v in catalog)
        missing = [c for c in concepts if (c.slug, key) not in self.memo]
        if missing:
            found, _ = await real_scout(missing, catalog, get_embedder(), preferred_ids, known_vectors, limits)
            self.memo.update({(c.slug, key): found[c.slug] for c in missing})
        return {c.slug: self.memo[(c.slug, key)] for c in concepts}, known_vectors or {}


async def reached_instead_of_judging(deps, roadmap_id, works, preferred_ids, counts, totals, save_empty=True):
    mapped = set()
    for w in works:
        hit = any(deps.store.state.get(c.youtube_id) == "transcript" for c in deps.store.candidates.get(w.id, []))
        if hit or save_empty:
            await deps.store.save_segments(roadmap_id, w.id, ["video"] if hit else [])
        if hit:
            mapped.add(w.concept.slug)
    return mapped


class Store(MemoryResolveStore):
    def __init__(self, data: dict) -> None:
        super().__init__(None)
        self.data, self.vectors = data, dict(data["vectors"])

    async def load_catalog(self, channel_ids, max_age_days):
        return {c: self.data["catalog"].get(c, []) for c in channel_ids}

    async def save_catalog(self, items):
        pass

    async def save(self, video, segments, chunks, vectors, source):
        self.state[video.youtube_id] = "transcript"


class NoYouTube:
    async def channel_by_handle(self, handle):
        return None

    async def list_upload_ids(self, playlist, cap):
        return []

    async def video_details(self, ids):
        return []


class NoEmbedding:
    async def embed(self, texts):
        return [[1.0] + [0.0] * 383 for _ in texts]


class World:
    """One fresh roadmap: nothing cached, nothing spent."""

    def __init__(self, data: dict, cap: int) -> None:
        self.data, self.cap = data, cap
        self.plans = [resolver.ModulePlan(p.module_id, p.concepts, p.size) for p in data["plans"]]
        self.store = Store(data)
        self.store.plans = self.plans
        self.spent, self.module_spent = 0, {}
        self.over_share_buys = 0

    async def prepare(self, code, module_id: str, over: int = 0) -> None:
        world = self
        plan = next(p for p in self.plans if p.module_id == module_id)
        self.store.work = resolver.ModuleWork(self.data["topics"], self.data["preferred"], plan.concepts)

        class Ledger(MemoryLedger):
            async def used(self, service):
                return world.spent if service == "supadata_credits" else 0

            async def spend(self, service, amount):
                if service != "supadata_credits":
                    return
                if world.spent + amount > world.cap:
                    raise BudgetExceeded(service, world.spent, amount, world.cap)
                world.spent += amount
                world.module_spent[current_module()] = world.module_spent.get(current_module(), 0) + amount

        ledger = Ledger()

        class Provider:
            async def fetch(self, video_id):
                await ledger.spend("supadata_credits", 1)
                return [TranscriptSegment(text="x", start_s=0, end_s=70)]

        real_share_left, real_choose = getattr(code, "share_left", None), getattr(code, "choose_video", None)
        share: dict[str, int] = {}

        def share_or_more(plans, mid, so_far, cap=None):
            share[mid] = real_share_left(plans, mid, so_far, cap)
            others = sum(1 for p in plans if p.module_id != mid and not p.prepared)
            return max(share[mid], min(share[mid] + over, world.cap - world.spent - others))

        def choose_within(own, others, durations, eligible, weight):
            pick = real_choose(own, others, durations, eligible, weight)
            if pick is not None and world.module_spent.get(module_id, 0) >= share[module_id]:
                if sum(pick in per_video for per_video in own.values()) < 2:
                    return None
                world.over_share_buys += 1
            return pick

        kwargs = dict(store=self.store, youtube=NoYouTube(), transcripts=Provider(), embedder=NoEmbedding(), ledger=ledger, provider="gemini", api_key="-")
        if "spent" in code.Deps.__dataclass_fields__:           # the newest interface: what was spent, per module
            async def spent(mid):
                return Spent(world.spent, world.module_spent.get(mid, 0))
            deps = code.Deps(spent=spent, **kwargs)
        else:                                                   # the older resolver only knew how many credits the roadmap had left
            async def left():
                return max(0, world.cap - world.spent)
            deps = code.Deps(credits_left=left, **kwargs)
        if over:
            code.share_left, code.choose_video = share_or_more, choose_within
        try:
            await code.resolve_module(deps, roadmap_id="r", user_id="u", module_id=module_id)
        finally:
            if over:
                code.share_left, code.choose_video = real_share_left, real_choose
        plan.prepared = True

    def reached(self, module_ids: list[str]) -> tuple[int, int]:
        works = [w for p in self.plans if p.module_id in module_ids for w in p.concepts]
        hit = sum(any(self.store.state.get(c.youtube_id) == "transcript" for c in self.store.candidates.get(w.id, [])) for w in works)
        return hit, len(works)


def module_orders(ids: list[str], extra: int) -> list[list[str]]:
    rng, orders = random.Random(1), [list(ids), list(reversed(ids))]
    for _ in range(extra):
        order = list(ids)
        rng.shuffle(order)
        orders.append(order)
    return orders


def older_resolver(revision: str) -> types.ModuleType:
    source = subprocess.run(["git", "show", f"{revision}:backend/app/pipeline/resolver.py"], capture_output=True, check=True).stdout.decode("utf-8")
    module = types.ModuleType("older_resolver")
    import sys
    sys.modules[module.__name__] = module                        # dataclasses looks its module up by name
    exec(compile(source, f"resolver.py@{revision}", "exec"), module.__dict__)
    return module


async def replay(code, data: dict, cap: int, orders: list[list[str]], scope: list[str], over: int) -> str:
    reached, spent, total, extra = [], [], 0, 0
    for order in orders:
        world = World(data, cap)
        for module_id in order:
            await world.prepare(code, module_id, over)
        hit, total = world.reached(scope)
        reached.append(hit)
        spent.append(world.spent)
        extra += world.over_share_buys
    return (f"reached {statistics.mean(reached):5.1f} of {total} ({min(reached)}-{max(reached)}), credits {statistics.mean(spent):.1f}, "
            f"bought over the share {extra}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--roadmap", default=SAMPLE)
    parser.add_argument("--over", type=int, nargs="+", default=[0, 1, 2, 3], help="allowances over a module's share to compare")
    parser.add_argument("--orders", type=int, default=300, help="random module orders, besides forward and reverse")
    parser.add_argument("--old", help="also replay the resolver as it was at this git revision")
    args = parser.parse_args()

    data = await load(args.roadmap)
    base = resolver.get_limits()
    cap = base.supadata.credits_per_roadmap
    ids = [p.module_id for p in data["plans"]]
    orders = module_orders(ids, args.orders)
    print(f"{len(ids)} modules, {sum(p.size for p in data['plans'])} concepts, {sum(len(v) for v in data['catalog'].values())} videos in the catalogue, "
          f"{len(orders)} module orders, cap {cap}")

    rules = [(f"share, up to {n} over", resolver, n) for n in args.over]
    if args.old:
        rules.insert(0, (f"resolver at {args.old}", older_resolver(args.old), 0))
    candidates = Candidates()
    for label, code, over in rules:
        code.scout, code.map_concepts = candidates, reached_instead_of_judging
        print(f"\n{label}")
        print("   all modules       :", await replay(code, data, cap, orders, ids, over))
        print("   first two modules :", await replay(code, data, cap, [ids[:2]], ids[:2], over))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
