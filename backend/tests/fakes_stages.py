"""
fakes_stages.py - an in-memory database for roadmaps made of stages, and a fake model for every step of building one.

Why this file exists: the routes, the build job and the notes job are real code; only the SQL and the model are replaced. So a test can stop a
job at any single model call, fail it, delete the roadmap under it or run it again, and compare what is left. The real SQL has its own check:
`python -m scripts.smoke_subjects_db` on a local database.
"""
import copy
import json
import re
from contextlib import asynccontextmanager
from uuid import uuid4

from app.algorithms import core_check, core_match
from app.db import core_repo, erase_repo, quota_repo, repo, stages_repo, subjects_repo
from app.db.repo import ResumeState, RoadmapAccess
from app.db.session import get_session
from app.ingestion.embedder import FakeEmbedder
from app.llm import gateway
from app.schemas.cores import PublishedCore
from tests import fakes_planner
from tests.fakes_cores import alpha
from tests.fakes_subjects import FakeSubjectModel

USER = "00000000-0000-4000-8000-0000000000aa"


def core_published() -> PublishedCore:
    from datetime import date
    core, problems = core_check.read(json.dumps(alpha()))
    assert core is not None, problems
    return PublishedCore(subject="ztest-alpha", version=2, published_on=date(2026, 12, 27), check_again=date(2027, 6, 27), core=core)


class FakeModel(FakeSubjectModel):
    """The subject steps, plus the profile, market, outline and notes steps of the planner.

    Every subject gets its own topics ("<subject> idea 0" ...). A test may set `words[subject]` to choose them, and `script` to fail or stop."""

    def __init__(self) -> None:
        super().__init__()
        self.planner = fakes_planner.FakeModel()
        self.words: dict[str, list[str]] = {}
        self.answers["SharedAnswer"] = lambda user: {"pairs": [{"n": n, "same": True} for n in range(1, user.count('"n":') + 1)]}
        self.after = lambda _number: None          # called with the number of each request, before it answers

    async def request(self, **kwargs) -> gateway.LLMResult:
        system, user = kwargs["messages"][0]["content"], kwargs["messages"][1]["content"]
        step = json.loads(system.split("It must match this JSON Schema:\n")[1])["title"]
        how = self.script(step, user)
        self.requests.append({"step": step, "system": system, "user": user, "model": kwargs["model"]})
        self.after(len(self.requests))
        if how:
            raise gateway.LLMError(f"Fake failure ({how}) sk-test-secret-123.", how)
        answer = self.answer(step, user)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return gateway.LLMResult(text=text, model=kwargs["model"], tokens_in=1, tokens_out=1, seconds=0.0, finish_reason="stop")

    def answer(self, step: str, user: str):
        if step == "ConceptOutline":
            subject = json.loads(user.split("<topics>")[1].split("</topics>")[0])[0]
            key = re.sub(r"[^a-z0-9]+", "-", subject.lower()).strip("-")
            words = self.words.get(subject) or [f"{key.replace('-', '')}x{n}" for n in range(26)]     # one word each: no two look alike
            concepts = [{"slug": f"{key}-c{n}", "title": title, "module": f"m{n // 9 + 1}", "level": "core", "summary": f"About {title}.",
                         "est_minutes": 30, "market_weight": round(1 - n / 100, 2)} for n, title in enumerate(words)]
            modules = [{"slug": m, "title": f"{subject} part {m[1:]}"} for m in dict.fromkeys(c["module"] for c in concepts)]
            edges = [{"source": concepts[0]["slug"], "target": concepts[1]["slug"], "kind": "prerequisite"}] if len(concepts) > 1 else []
            return {"modules": modules, "concepts": concepts, "edges": edges}
        if step in fakes_planner.STEP_OF and step not in self.answers:
            return self.planner.answer(fakes_planner.STEP_OF[step], user)
        return super().answer(step, user)


class FakeSession:
    @asynccontextmanager
    async def begin(self):
        yield

    async def commit(self):
        pass

    async def execute(self, *a, **k):
        raise AssertionError("the database was reached without a faked repo function")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class Store:
    """One learner's roadmap made with the subject form, as the database would hold it."""

    def __init__(self) -> None:
        self.roadmap = None
        self.analysis: dict = {}
        self.intake: str | None = None
        self.plan: dict = {}
        self.status = ""
        self.title = ""
        self.stages: list[dict] = []
        self.modules: list[dict] = []
        self.concepts: list[dict] = []
        self.edges: set[tuple] = set()
        self.steps: list = []                # concept ids, in study order
        self.jobs: list[dict] = []
        self.profile = None
        self.market = None
        self.planned_today = 0
        self.deleted = False
        self.runs: list[tuple[str, dict]] = []      # background jobs the routes asked for

    # ---------- what tests look at ----------

    def stage(self, slug: str) -> dict:
        return next(s for s in self.stages if s["slug"] == slug)

    def states(self) -> dict[str, str]:
        return {s["slug"]: s["state"] for s in self.stages}

    def of_stage(self, slug: str) -> list[dict]:
        modules = {m["slug"] for m in self.modules if m["stage"] == slug}
        return [c for c in self.concepts if c["module"] in modules]

    def job(self, job_id=None) -> dict:
        return next(j for j in self.jobs if j["id"] == job_id) if job_id else self.jobs[-1]

    def stop(self) -> int:
        stopped = 0
        for job in self.jobs:
            if job["status"] in ("queued", "running"):
                job.update(status="failed", error=repo.format_error("stopped", stages_repo.STOPPED))
                stopped += 1
        return stopped

    def shape(self) -> dict:
        """Everything a finished build leaves, without ids: two builds of the same form must give the same."""
        title = {c["id"]: c["slug"] for c in self.concepts}
        return {"stages": [(s["slug"], s["state"], s["position"]) for s in sorted(self.stages, key=lambda s: s["position"])],
                "modules": [(m["slug"], m["stage"]) for m in sorted(self.modules, key=lambda m: m["position"])],
                "concepts": sorted((c["slug"], c["title"], c["priority"], c["description"]) for c in self.concepts),
                "edges": sorted((title[a], title[b], k) for a, b, k in self.edges),
                "order": [title[i] for i in self.steps]}

    def concept(self, **fields) -> dict:
        row = {"id": uuid4(), "slug": "", "title": "", "module": "", "level": "core", "description": "", "why_it_matters": "",
               "relates_to_summary": "", "priority": "good", "interview_first": False, "rank": None, "est_minutes": 30, "market_weight": 0.5,
               "seen_in": [], "prepared": False} | fields
        self.concepts.append(row)
        return row


def install(monkeypatch, store: Store, settings) -> None:
    """Replace every repo function the subject routes and jobs use."""
    s = store

    def fake(module, name):
        def add(fn):
            monkeypatch.setattr(module, name, fn)
            return fn
        return add

    # ---------- cores ----------
    @fake(core_repo, "find_cores")
    async def find_cores(_s, names, _e):
        cores = [("ztest-alpha", ["Zeta Alpha", "Alpha"])]
        closeness = {"Zeta Alpha": 0.0, "Alpha": 0.0}
        return [core_match.match(n, cores, closeness | ({"Alpha": 0.99} if n.startswith("Alphy") else {}), unsure_at=0.8) for n in names]

    @fake(core_repo, "current_cores")
    async def current_cores(_s):
        return {"ztest-alpha": core_published()}

    @fake(core_repo, "load_version")
    async def load_version(_s, _subject, _version):
        return core_published()

    @fake(core_repo, "copy_core")
    async def copy_core(_s, _user, subject, roadmap_id=None):
        s.stages.append({"slug": subject, "title": "Zeta Alpha", "position": len(s.stages) + 1, "level": None, "reason": "", "state": "ready",
                         "basic": False, "plan": {"core": {"subject": subject, "version": 2}}})
        module = {"slug": f"{subject}.first", "title": "First", "stage": subject, "position": len(s.modules) + 1}
        s.modules.append(module)
        for slug, title in (("one", "Quorble"), ("two", "Flimmet")):
            row = s.concept(slug=f"{subject}.{slug}", title=title, module=module["slug"], description=f"What {title} is.", prepared=True)
            s.steps.append(row["id"])
        return core_repo.Copied(str(roadmap_id), subject, 2, 1, 2, {})

    # ---------- the roadmap and its stages ----------
    @fake(stages_repo, "create_roadmap")
    async def create_roadmap(_s, _user, *, title, topics, intake_json, planner):
        s.roadmap, s.title, s.intake, s.plan, s.status, s.deleted = uuid4(), title, intake_json, {"planner": planner}, "planning", False
        return s.roadmap

    @fake(stages_repo, "add_stage")
    async def add_stage(_s, _rid, *, slug, title, position, level, reason, plan):
        s.stages.append({"slug": slug, "title": title, "position": position, "level": level, "reason": reason, "state": "waiting",
                         "basic": False, "plan": copy.deepcopy(plan)})

    @fake(stages_repo, "set_stage")
    async def set_stage(_s, _rid, slug, *, state=None, patch=None, basic=None):
        row = s.stage(slug)
        row["state"] = state or row["state"]
        row["basic"] = row["basic"] if basic is None else basic
        row["plan"] |= json.loads(json.dumps(patch or {}))

    @fake(stages_repo, "add_saved_steps")
    async def add_saved_steps(_s, _rid, slug, steps):
        s.stage(slug)["plan"].setdefault("saved", {}).update(json.loads(json.dumps(steps)))

    @fake(stages_repo, "set_status")
    async def set_status(_s, _rid):
        active = any(j["status"] in ("queued", "running") for j in s.jobs)
        s.status = "ready" if any(x["state"] == "ready" for x in s.stages) else "planning" if active else "failed"

    @fake(stages_repo, "existing_topics")
    async def existing_topics(_s, _rid, besides):
        stage_of = {m["slug"]: m["stage"] for m in s.modules}
        return [{"id": str(c["id"]), "title": c["title"], "stage": stage_of[c["module"]]} for c in s.concepts if stage_of[c["module"]] != besides]

    @fake(stages_repo, "has_content")
    async def has_content(_s, _rid, stage):
        return any(m["stage"] == stage for m in s.modules)

    @fake(stages_repo, "write_stage")
    async def write_stage(_s, _rid, stage, outline, order, priorities, links):
        start = len(s.modules)
        for i, m in enumerate(outline.modules, 1):
            s.modules.append({"slug": f"{stage}.{m.slug}", "title": m.title, "stage": stage, "position": start + i})
        ids = {}
        for c in outline.concepts:
            priority, rank = priorities.get(c.slug, ("good", None))
            ids[c.slug] = s.concept(slug=f"{stage}.{c.slug}", title=c.title, module=f"{stage}.{c.module}", level=c.level, priority=priority,
                                    interview_first=priority == "must", rank=rank, est_minutes=c.est_minutes,
                                    market_weight=c.market_weight)["id"]
        s.edges |= {(ids[e.source], ids[e.target], e.kind) for e in outline.edges}
        by_text = {str(c["id"]): c["id"] for c in s.concepts}
        s.edges |= {(by_text[source], ids[target], "prerequisite") for source, target in links}
        s.steps += [ids[slug] for slug in order]

    @fake(stages_repo, "write_content")
    async def write_content(_s, _rid, stage, details):
        written = 0
        for slug, d in details.items():
            row = next((c for c in s.concepts if c["slug"] == f"{stage}.{slug}"), None)
            if row is not None and not row["description"]:
                row.update(description=d.description, why_it_matters=d.why_it_matters)
                written += 1
        return written

    @fake(stages_repo, "stage_concepts")
    async def stage_concepts(_s, _rid, stage):
        title = {m["slug"]: m["title"] for m in s.modules}
        order = {m["slug"]: m["position"] for m in s.modules}
        return [{"slug": c["slug"].removeprefix(f"{stage}."), "title": c["title"], "level": c["level"],
                 "module": c["module"].removeprefix(f"{stage}."), "module_title": title[c["module"]], "est_minutes": c["est_minutes"],
                 "written": bool(c["description"]), "quote": next((n.get("quote", "") for n in c["seen_in"] if n.get("kind") == "extra"), "")}
                for c in sorted(s.of_stage(stage), key=lambda c: (order[c["module"]], c["slug"]))]

    @fake(stages_repo, "stage_counts")
    async def stage_counts(_s, _rid):
        return {x["slug"]: (len(rows), sum(bool(c["description"]) for c in rows), sum(c["est_minutes"] for c in rows))
                for x in s.stages if (rows := s.of_stage(x["slug"]))}

    @fake(stages_repo, "stage_needs")
    async def stage_needs(_s, _rid):
        stage_of = {m["slug"]: m["stage"] for m in s.modules}
        where = {c["id"]: stage_of[c["module"]] for c in s.concepts}
        needs: dict[str, set[str]] = {}
        for a, b, kind in s.edges:
            if kind == "prerequisite" and where[a] != where[b]:
                needs.setdefault(where[b], set()).add(where[a])
        return needs

    @fake(stages_repo, "reorder")
    async def reorder(_s, _rid, stages):
        place = {slug: i for i, slug in enumerate(stages, 1)}
        for row in s.stages:
            row["position"] = place[row["slug"]]
        for n, m in enumerate(sorted(s.modules, key=lambda m: (place[m["stage"]], m["position"])), 1):
            m["position"] = n
        stage_of = {m["slug"]: m["stage"] for m in s.modules}
        where = {c["id"]: place[stage_of[c["module"]]] for c in s.concepts}
        s.steps = sorted(s.steps, key=lambda i: where[i])          # stable: inside a stage nothing moves

    @fake(stages_repo, "stop_jobs")
    async def stop_jobs(_s, _rid):
        return s.stop()

    @fake(stages_repo, "job_active")
    async def job_active(_s, job_id):
        return not s.deleted and s.job(job_id)["status"] in ("queued", "running")

    @fake(stages_repo, "active_jobs")
    async def active_jobs(_s, _rid):
        return [{"id": j["id"], "kind": j["kind"], "stage_slug": j["counts"].get("stage_slug")} for j in s.jobs
                if j["status"] in ("queued", "running")]

    @fake(stages_repo, "stages_planned_today")
    async def stages_planned_today(_s, _user):
        return s.planned_today + sum(j["counts"].get("stages_planned", 0) for j in s.jobs)

    def new_job(kind: str, **counts):
        job = {"id": uuid4(), "kind": kind, "status": "queued", "stage": None, "error": None, "counts": counts}
        s.jobs.append(job)
        return job["id"]

    @fake(stages_repo, "create_notes_job")
    async def create_notes_job(_s, _rid, _user, stage):
        return new_job("write_notes", stage_slug=stage)

    # ---------- what the subject form keeps ----------
    @fake(subjects_repo, "save_analysis")
    async def save_analysis(_s, _rid, analysis):
        s.analysis = json.loads(json.dumps(analysis))

    @fake(subjects_repo, "create_job")
    async def create_job(_s, _rid, _user):
        return new_job("build_stages")

    @fake(subjects_repo, "load_built")
    async def load_built(_s, rid, user):
        if s.deleted or not s.analysis or user != USER or rid != s.roadmap:
            return None
        build = next((j for j in reversed(s.jobs) if j["kind"] == "build_stages"), None)
        return copy.deepcopy({"analysis": s.analysis, "intake": json.loads(s.intake), "plan": s.plan, "status": s.status,
                              "stages": sorted(s.stages, key=lambda x: x["position"]), "job": build})

    @fake(subjects_repo, "set_personal")
    async def set_personal(_s, _rid, stage, state):
        s.stage(stage)["plan"]["personal"] = dict(state)

    @fake(subjects_repo, "topics")
    async def topics(_s, _rid, stage):
        order = {i: n for n, i in enumerate(s.steps)}
        rows = [c for c in s.of_stage(stage) if c["module"] != f"{stage}.{subjects_repo.EXTRAS_MODULE}"]
        return [{"id": c["id"], "slug": c["slug"].removeprefix(f"{stage}."), "title": c["title"]} for c in sorted(rows, key=lambda c: order[c["id"]])]

    @fake(subjects_repo, "add_note")
    async def add_note(_s, concept_id, note):
        row = next(c for c in s.concepts if c["id"] == concept_id)
        if not any(n["kind"] == note["kind"] for n in row["seen_in"]):
            row["seen_in"].append(note)

    @fake(subjects_repo, "apply_personal")
    async def apply_personal(_s, rid, stage, checked, notes):
        own = {t["slug"]: t["id"] for t in await subjects_repo.topics(_s, rid, stage)}
        raised = {slug: why for slug, why in checked.raised.items() if slug in own}
        for slug, why in raised.items():
            row = next(c for c in s.concepts if c["id"] == own[slug])
            row.update(priority="must", interview_first=True)
            await subjects_repo.add_note(_s, own[slug], why.note("raised"))
        if checked.added:
            module = f"{stage}.{subjects_repo.EXTRAS_MODULE}"
            s.modules.append({"slug": module, "title": subjects_repo.EXTRAS_TITLE, "stage": stage, "position": len(s.modules) + 1})
            for i, extra in enumerate(checked.added, 1):
                note = notes.get(extra.title)
                row = s.concept(slug=f"{stage}.you-{i}", title=extra.title, module=module, level=extra.level, priority="must",
                                interview_first=True, description=note.description if note else "", market_weight=1.0,
                                seen_in=[extra.why.note("extra")])
                s.edges |= {(own[before], row["id"], "prerequisite") for before in extra.needs if before in own}
                s.steps.append(row["id"])
        return len(raised), len(checked.added)

    @fake(subjects_repo, "notes_of")
    async def notes_of(_s, _rid):
        notes = {str(c["id"]): c["seen_in"] for c in s.concepts if c["seen_in"]}
        module = next((uuid4() for m in s.modules if m["slug"].endswith(".for-you")), None)
        return notes, [str(c["id"]) for c in s.concepts if c["prepared"]], module

    # ---------- shared repo functions ----------
    @fake(repo, "update_job")
    async def update_job(_s, job_id, *, only_active=False, counts=None, **changes):
        job = s.job(job_id)
        if only_active and job["status"] not in ("queued", "running"):
            return
        if counts is not None:
            job["counts"] = {k: v for k, v in counts.items()} | {k: v for k, v in job["counts"].items() if k == "stage_slug" or k.startswith("pack_")}
        job.update(changes)

    @fake(repo, "save_learner_profile")
    async def save_learner_profile(_s, _rid, _user, profile):
        s.profile = profile

    @fake(repo, "load_resume_state")
    async def load_resume_state(_s, _rid, _user):
        return ResumeState(intake=None, profile=s.profile, progress=None)

    @fake(repo, "load_latest_market_snapshot")
    async def load_market(_s, _domain):
        return s.market

    @fake(repo, "save_market_snapshot")
    async def save_market(_s, snapshot):
        s.market = snapshot

    @fake(repo, "merge_plan")
    async def merge_plan(_s, _rid, patch):
        s.plan |= patch

    @fake(repo, "roadmap_access")
    async def access(_s, rid, user):
        return RoadmapAccess(is_owner=True, is_sample=False) if rid == s.roadmap and not s.deleted and user == USER else None

    @fake(repo, "has_active_job")
    async def has_active_job(_s, _rid, *, besides_builds=False):
        return any(j["status"] in ("queued", "running") and not (besides_builds and j["kind"] == "build_stages") for j in s.jobs)

    @fake(erase_repo, "is_ready")
    async def ready(_s):
        return True

    @fake(quota_repo, "web_credits_today")
    async def web_used(_s, _user):
        return 0

    from app.api import deps, subjects as api
    from app.auth import AuthUser
    from app.main import app
    from app.pipeline import runner

    monkeypatch.setattr(runner, "market_search", lambda *_a, **_k: None)

    def task(kind):
        async def run(**kwargs):
            s.runs.append((kind, kwargs))
        return run

    monkeypatch.setattr(api, "run_build_job", task("build"))
    monkeypatch.setattr(api, "run_notes_job", task("notes"))

    async def session():
        yield FakeSession()

    async def auth():
        return AuthUser(id=USER, email="me@example.com", email_verified=True)

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[deps.optional_auth_user] = auth
    app.dependency_overrides[api.embedder] = FakeEmbedder
    monkeypatch.setattr(deps, "invited_emails", lambda: frozenset({"me@example.com"}))
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", {name: [0.0] * len(waits) for name, waits in gateway.BACKOFF_SECONDS.items()})
    for name, value in (("subjects_enabled", True), ("subject_cores", True), ("new_planner", False), ("projects_enabled", False)):
        monkeypatch.setattr(settings, name, value)
