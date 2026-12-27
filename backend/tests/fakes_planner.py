"""
fakes_planner.py - a fake model and a fake database for running a whole planning job in a test (no network, no database, no cost).

Why this file exists:
- The model is faked at the lowest point (`gateway._request`), so everything above it is the real code: prompts, answer checking, repairs,
  retries, the planners and the job runner.
- The database fake keeps what was committed, so a test can stop a job at any point, run it again as a retry, and look at what was asked twice.
  A write becomes visible only when its transaction ends without an error, as in the real database.

The fake model knows which step is asking from the name of the JSON schema it was sent. `script` can change its answer: give a function
(step, user message) -> None (answer normally) | "wrong" | "cut" | an LLMError kind.
"""
import asyncio
import json
import re
from contextlib import asynccontextmanager
from uuid import uuid4

from pydantic import BaseModel

from app.db.repo import ResumeState
from app.ingestion.embedder import FakeEmbedder
from app.llm import gateway
from app.pipeline import runner
from app.schemas.graph import ConceptDetail
from app.schemas.profile import Intake
from app.settings import Settings

STARTER = "Hand Tools"
CASES = "Whole Bicycle Faults"
AREAS = [("Hand Tools", "Spanners, tyre levers and a chain tool.", "starter"),
         ("Wheels and Tyres", "Rims, spokes, hubs, inner tubes and tyre pressure.", "subject"),
         ("Gears and Chain", "Chain, cogs, derailleurs, cable tension and gear ratios.", "subject"),
         ("Brakes", "Pads, rotors, levers, fluid and brake adjustment.", "subject"),
         ("Whole Bicycle Faults", "One real ride followed through, and finding the cause of common faults.", "cases")]

TOPIC_WORDS = {
    "Hand Tools": ["spanner", "wrench", "allen", "stand", "gauge", "brush", "grease"],      # 7: more than a starter area may hold
    "Wheels and Tyres": ["rim", "spoke", "hub", "tube", "pressure", "truing", "bearing", "valve"],
    "Gears and Chain": ["chain", "cog", "derailleur", "cable", "ratio", "cassette", "shifting", "wear"],
    "Brakes": ["pad", "rotor", "lever", "fluid", "caliper", "bleeding", "fade", "squeal"],
    "Whole Bicycle Faults": ["creak", "wobble", "skip", "drag", "puncture", "misalignment", "looseness", "corrosion"],
}
UNCLAIMED = "Lights and reflectors"     # a standard part that no area claims and no list writes a topic for

MARKET = {"domain": "x", "skills": [{"skill": "Truing", "category": "fundamental", "weight": 0.8}]}
PROFILE = {"levels": [{"domain": "Bicycle repair", "level": "beginner", "reason": "Not mentioned in the form."}], "known_concepts": [],
           "target_depth": "core", "deadline_days": None, "feasibility": "comfortable", "feasibility_note": "There is time."}

STEP_OF = {"LearnerProfile": "profile", "MarketSnapshot": "market", "ProfilerQuestions": "questions", "AreaList": "areas", "TopicList": "topics",
           "StarterTopicList": "topics", "CourseList": "course", "Editor": "editor", "ExactPicks": "priority", "Needs": "links",
           "ExactDetails": "details",
           "ConceptOutline": "outline", "ModuleDetails": "old_details"}


class Stop(Exception):
    """The job is stopped from outside, right after something was saved."""


def _detail(slug: str) -> dict:
    return {"slug": slug, "description": f"What {slug} is.", "why_it_matters": "w", "relates_to_summary": "r", "key_terms": ["rim"],
            "interview_questions": [{"question": f"How do you check {slug}?"}]}


class FakeModel:
    def __init__(self, areas=None, words=None) -> None:
        self.areas, self.words = areas or AREAS, words or TOPIC_WORDS
        self.profile = PROFILE
        self.edit: dict | None = None           # a test may give the editor's whole answer
        self.requests: list[dict] = []          # every request: step, what was sent, whether a usable answer came back
        self.script = lambda _step, _user: None

    def calls(self, step: str) -> list[dict]:
        return [r for r in self.requests if r["step"] == step]

    async def request(self, **kwargs) -> gateway.LLMResult:
        system, user = kwargs["messages"][0]["content"], kwargs["messages"][1]["content"]
        step = STEP_OF[json.loads(system.split("It must match this JSON Schema:\n")[1])["title"]]
        how = self.script(step, user)
        entry = {"step": step, "ok": how is None, "user": user, "system": system,
                 **{k: kwargs[k] for k in ("model", "max_tokens", "timeout", "thinking", "temperature", "json_mode")}}
        self.requests.append(entry)
        await asyncio.sleep(0)
        if how not in (None, "wrong", "cut"):
            raise gateway.LLMError(f"Fake failure ({how}).", how)
        text = json.dumps(self.answer(step, user)) if how is None else '{"nonsense": true}' if how == "wrong" else '{"areas": [{"na'
        return gateway.LLMResult(text=text, model=kwargs["model"], tokens_in=1, tokens_out=1, seconds=0.0,
                                 finish_reason="length" if how == "cut" else "stop")

    def area_list(self) -> dict:
        """Two standard parts for each subject area, and one that nobody claims."""
        course, areas = [], []
        for name, line, kind in self.areas:
            covers = []
            if kind == "subject":
                for word in self.words[name][:2]:
                    course.append({"n": len(course) + 1, "heading": f"{word} care"})
                    covers.append(len(course))
            areas.append({"name": name, "line": line, "kind": kind, "covers": covers})
        course.append({"n": len(course) + 1, "heading": UNCLAIMED})
        return {"usual_background": "They can ride a bicycle.", "course": course, "areas": areas}

    def editor(self, user: str) -> dict:
        """Removes the near repeats and one stray topic, adds one missing topic and takes out one wrong prerequisite."""
        headings = re.findall(r"^(\d+)\. (.+)$", user.split("<headings>\n")[1].split("</headings>")[0], re.MULTILINE)
        plan = user.split("<plan>\n")[1].split("</plan>")[0]
        rows = re.findall(r"^(t\d+) \| \w+ \| needs: ([^|]+) \| ([^:]+): ", plan, re.MULTILINE)
        areas = re.findall(r"^(a\d+) \| (\w+) \| ", plan, re.MULTILINE)
        ids = {name: topic_id for topic_id, _needs, name in rows}
        covered = [{"n": int(n), "topics": [i for i, _needs, name in rows if text.split()[0] in name.split()][:2]} for n, text in headings]
        repeats = [{"both": name, "keep": ids[name.removesuffix(" again")], "drop": topic_id, "line": ""}
                   for topic_id, _needs, name in rows if name.endswith(" again")]
        stray = [{"why": "car repair", "id": topic_id} for topic_id, _needs, name in rows if "squeal" in name]
        missing = [{"name": "Fitting a bicycle lamp", "line": "Fit a lamp and check its angle.", "level": "core", "type": "practical",
                    "area": next(a for a, kind in areas if kind == "subject"), "after": "", "needs": []}]
        wrong = [{"topic": topic_id, "need": needs.split(",")[0].strip()} for topic_id, needs, _name in rows if needs.strip() != "-"][:1]
        return {"covered": covered, "repeats": repeats, "off_subject": stray[:1], "missing": missing, "wrong_needs": wrong}

    def answer(self, step: str, user: str) -> dict:
        if step == "profile":
            return self.profile
        if step == "market":
            return MARKET
        if step == "questions":
            return {"questions": []}
        if step == "areas":
            return self.area_list()
        if step == "topics":
            area = user.split("<area>\n")[1].split(":")[0]
            names = [f"The {word} of a bicycle" for word in self.words[area]]
            return {"course": list(self.words[area]), "asked": [],
                    "topics": [{"name": name, "line": f"Explain: {name}.", "level": "foundation" if i < 2 else "core" if i < 5 else "advanced",
                                "type": "concept", "needs": [names[0]] if i == 2 else []} for i, name in enumerate(names)]}
        if step == "course":       # a name the plan has (words in another order), a basic and a main topic it lacks, and a near repeat
            area = user.split("<area>\n")[1].split("\n")[0]
            word = self.words[area][0]
            rows = [(f"A bicycle {word}", "core"), (f"Parts around the {word}", "foundation"), (f"Choosing a {word}", "core"),
                    (f"The {word} of a bicycle again", "core")]
            return {"topics": [{"name": name, "line": f"Explain: {name}.", "level": level, "type": "concept"} for name, level in rows]}
        if step == "editor":
            return self.edit or self.editor(user)
        if step == "priority":
            blocks = re.split(r"\n(?=g\d+\n)", user.split("<groups>\n")[1])
            return {"groups": [{"group": b.split()[0], "most": ids[:2], "least": ids[2:4]} for b in blocks
                               for ids in [re.findall(r"^(t\d+) \|", b, re.MULTILINE)]]}
        if step == "links":
            last = re.findall(r"^(t\d+) \|", user, re.MULTILINE)[-1]
            foundation = user.split("<foundation>")[1].split("</foundation>")[0].split(", ")
            return {"topics": [{"id": i, "quick": True, "needed_by": [last]} for i in foundation]}
        if step == "outline":
            low = 30
            modules = [{"slug": f"m{n}", "title": f"Module {n}"} for n in (1, 2, 3)]
            return {"modules": modules, "edges": [{"source": "m1.c0", "target": "m2.c10", "kind": "prerequisite"}],
                    "concepts": [{"slug": f"m{n // 10 + 1}.c{n}", "title": f"Concept {n}", "module": f"m{n // 10 + 1}", "level": "core",
                                  "summary": "A thing.", "est_minutes": 30} for n in range(low)]}
        slugs = json.loads(user.split("<module_concepts>")[1].split("</module_concepts>")[0])
        return {"concepts": [_detail(s) for s in slugs]}


def _plain(value):
    """Anything a repo function was given, as JSON-ready data (ids of this run removed by the caller)."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class _Session:
    def __init__(self, db: "FakeDB") -> None:
        self.db, self.pending = db, []

    @asynccontextmanager
    async def begin(self):
        self.pending = []
        yield
        applied, self.pending = self.pending, []
        for apply in applied:
            apply()
        if self.db.stop is not None and self.db.stop(self.db):
            self.db.stop = None
            raise Stop()


class FakeDB:
    def __init__(self, intake: Intake | None = None) -> None:
        self.intake = intake or Intake(topics=["Bicycle repair"])
        self.ids = (uuid4(), uuid4())                       # roadmap, job
        self.writes: list[tuple[str, list]] = []            # committed writes, in order
        self.job: dict = {}
        self.profile = self.market = self.outline = self.graph = self.order = self.partial = None
        self.details: dict = {}
        self.plan: dict = {}
        self.priorities: dict = {}
        self.status = "planning"
        self.stop = None                                    # (db) -> True: stop the job right after this commit
        self.fail_write = None                              # name of a repo function that raises inside its transaction

    @asynccontextmanager
    async def session(self):
        yield _Session(self)

    def _writer(self, name: str, apply):
        async def fn(session, *args, **kwargs):
            if self.fail_write == name:
                raise RuntimeError("the database said no")

            def commit():
                args_out = [_plain(a) for a in args if a not in self.ids]
                self.writes.append((name, args_out + ([_plain(kwargs)] if kwargs else [])))
                apply(*args, **kwargs)
            session.pending.append(commit)
        return fn

    def install(self, monkeypatch, model: FakeModel, *, new_planner: bool) -> None:
        def update_job(_job, **fields):
            self.job.update(fields)

        def save_graph(_rid, graph, order):
            self.graph, self.order, self.priorities, self.partial = graph, order, {}, None

        def save_partial(_rid, progress, order=None):
            self.partial, self.details = progress, dict(progress.details)
            self.graph, self.order, self.priorities = None, order, {}

        fakes = {
            "update_job": update_job,
            "save_learner_profile": lambda _rid, _uid, profile: setattr(self, "profile", profile),
            "save_market_snapshot": lambda snapshot: setattr(self, "market", snapshot),
            "save_outline": lambda _rid, outline: setattr(self, "outline", outline),
            "save_details": lambda _rid, details: self.details.update(details),
            "save_graph": save_graph,
            "save_partial": save_partial,
            "set_roadmap_status": lambda _rid, status: setattr(self, "status", status),
            "merge_plan": lambda _rid, patch: self.plan.update(json.loads(json.dumps(patch))),
            "set_concept_priority": lambda _rid, priorities: self.priorities.update(priorities),
        }
        for name, apply in fakes.items():
            monkeypatch.setattr(runner.repo, name, self._writer(name, apply), raising=False)

        async def load_resume_state(_session, _rid, _uid):
            from app.agents.architect import ArchitectProgress
            progress = None
            if self.outline is not None:
                details = {s: d if isinstance(d, ConceptDetail) else ConceptDetail.model_validate(d) for s, d in self.details.items()}
                progress = ArchitectProgress(outline=self.outline, details=details)
            extra = {"plan": json.loads(json.dumps(self.plan))} if "plan" in ResumeState.__dataclass_fields__ else {}
            return ResumeState(intake=self.intake, profile=self.profile, progress=progress, **extra)

        async def load_market(_session, _domain):
            return self.market

        async def no_web_used(_session, _user):
            return 0

        monkeypatch.setattr(runner.repo, "load_resume_state", load_resume_state)
        monkeypatch.setattr(runner.repo, "load_latest_market_snapshot", load_market)
        monkeypatch.setattr(runner.quota_repo, "web_credits_today", no_web_used)
        monkeypatch.setattr(runner, "market_search", lambda *_a, **_k: None)
        monkeypatch.setattr(runner, "get_settings", lambda: Settings(database_url="postgresql://x", supabase_url="http://x",
                                                                     new_planner=new_planner, _env_file=None))
        if hasattr(runner, "get_embedder"):
            monkeypatch.setattr(runner, "get_embedder", FakeEmbedder)
        monkeypatch.setattr(gateway, "_request", model.request)
        monkeypatch.setattr(gateway, "BACKOFF_SECONDS", {name: [0.0] * len(waits) for name, waits in gateway.BACKOFF_SECONDS.items()})

    def run(self, *, resume: bool = False, deadline_seconds: float | None = None, provider: str = "gemini") -> None:
        roadmap_id, job_id = self.ids
        self.job = {}
        asyncio.run(runner.run_generate_job(
            job_id=job_id, roadmap_id=roadmap_id, user_id="u", provider=provider, api_key="test-key", resume=resume,
            intake=None if resume else self.intake, session_factory=self.session, deadline_seconds=deadline_seconds))
