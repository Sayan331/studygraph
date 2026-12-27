"""
frozen_eval_run.py - makes one run of the planner comparison: the app's real planning job, with stand-ins at its edges.

Why this file exists:
- The comparison must measure what a learner gets, so each run goes through `pipeline/runner.py` as the app does, old or new planner.
- The job's database is a stand-in kept in memory: no roadmap, job or profile row is ever written, so a test plan can never show up in the
  app. Any database function without a stand-in fails loudly.
- Every model answer and search result is saved as it arrives. A run stopped at any point is made again from the top and is answered from
  the saved ones, so nothing is asked or paid twice, whatever stopped it.
- The pages of the reference lists' sources are removed from search results before either planner sees them.
- Before anything is sent, and before a finished plan is accepted, the frozen copy is checked again: a run of an hour must not go on if a
  file under it changes.

Things a beginner may find surprising:
- A strong step must be answered by the strong model. When the app would give up on it and ask the light model instead, that request is
  refused and the try is thrown away: a run that fell back does not count.
- A daily limit is not a fall-back: the run stops before the light model is asked and goes on another day.
- The time limit of the planner's job is counted over all the sittings of a run, so stopping and continuing buys no extra time.
"""
import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.agents import market_analyst
from app.db import repo as real_repo
from app.ingestion.ledger import MemoryLedger
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import LimitedSearch, SearchResult
from app.llm import gateway, structured
from app.llm.gateway import LLMError, LLMResult
from app.pipeline import runner
from app.schemas.profile import Intake
from app.settings import NEW_PLANNER_DEADLINE_SECONDS, PLANNING_DEADLINE_SECONDS
from scripts import frozen_eval_core as core

PROVIDER = "gemini"                  # only the free tier's two models are compared
DEADLINES = {"old": PLANNING_DEADLINE_SECONDS, "new": NEW_PLANNER_DEADLINE_SECONDS}
_step: ContextVar[str] = ContextVar("frozen_eval_step", default="?")


def intake_for(subject: str) -> Intake:
    return Intake(topics=[core.SUBJECTS[subject]], goal="placement")


def write_json(path: Path, value) -> None:
    """Written beside the file first and then renamed, so a stop in the middle cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
    part.replace(path)


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def read_log(folder: Path) -> list[dict]:
    path = folder / "requests.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class Sitting:
    """One sitting of one try of one run. `send` makes a model request, `searcher(ledger)` gives the web search, `sites` are blocked,
    `guard()` lists what has changed in the frozen copy (empty = nothing)."""

    def __init__(self, *, folder: Path, state: dict, save_state, run_id: str, record: dict, sites: set[str], send, searcher, settings,
                 embedder, api_key: str, guard=lambda: []) -> None:
        self.folder, self.state, self.save_state, self.run_id, self.record = folder, state, save_state, run_id, record
        self.sites, self.send, self.searcher, self.settings, self.embedder, self.api_key = sites, send, searcher, settings, embedder, api_key
        self.subject, self.planner, _ = core.run_parts(run_id)
        self.strong = gateway.resolve_model(PROVIDER, "strong")
        self.light = gateway.resolve_model(PROVIDER, "cheap")
        self.cache = read_json(folder / "answers.json", {"llm": {}, "search": {}})
        self.answered: dict[str, int] = {}         # how many answers each identical request has had in this sitting
        self.stop = ""                             # why nothing more may be sent
        self.guard, self.changed = guard, []       # what was found changed in the frozen copy
        self.daily: set[str] = set()               # models whose free limit for today is reached
        self.strong_failure = ""
        self.job: dict = {}
        self.graph = self.order = None
        self.started = time.monotonic()
        self.before = record.get("seconds", 0.0)

    # ---------- the record of this try ----------

    def elapsed(self) -> float:
        return round(self.before + time.monotonic() - self.started, 1)

    def log(self, entry: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "requests.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S")} | entry) + "\n")
        self.record["seconds"] = self.elapsed()           # kept up to date, so a killed process loses no time
        self.save_state()

    def refuse(self, reason: str) -> LLMError:
        self.stop = self.stop or reason
        return LLMError(f"The comparison runner stopped the run ({self.stop}).", "stopped")     # a kind nothing retries or falls back from

    def check_copy(self) -> None:
        """Stop everything if the frozen copy is no longer as recorded."""
        if not self.stop:
            self.changed = self.guard()
            if self.changed:
                self.stop = "changed"

    # ---------- the model ----------

    async def ask(self, schema, **kwargs):
        """Remember which step a request belongs to: the answer's class name, plus the area."""
        user = kwargs.get("user", "")
        area = " " + user.split("<area>")[1].split("</area>")[0].split(":")[0].strip() if "<area>" in user else ""
        token = _step.set(schema.__name__ + area)
        try:
            return await self.real_ask(schema, **kwargs)
        finally:
            _step.reset(token)

    async def completion(self, **kwargs):
        """The gateway hides the provider's words, so look here whether a refusal is the limit for the DAY."""
        try:
            return await self.real_completion(**kwargs)
        except Exception as exc:
            if "perday" in str(exc).lower():
                self.daily.add(kwargs["model"])
            raise

    async def request(self, **request) -> LLMResult:
        """Every request to the provider passes here."""
        model, step = request["model"], _step.get()
        kind = step.split()[0]
        entry = {"step": step, "model": model}
        self.check_copy()
        if not self.stop:
            if kind in core.STRONG_STEPS and model != self.strong:        # the app is about to fall back
                self.stop = "no_connection" if self.strong_failure == "connection" else core.FELL_BACK
            elif model not in (self.strong, self.light) or (model == self.strong and kind not in core.STRONG_STEPS):
                self.stop = "wrong_model"
        if self.stop:
            self.log(entry | {"ok": False, "refused": self.stop})
            raise self.refuse(self.stop)

        same = hashlib.sha256(json.dumps([model, request["messages"], request["thinking"], request["max_tokens"]],
                                         ensure_ascii=False).encode()).hexdigest()
        number = self.answered.get(same, 0)                   # only answers count: a busy reply takes no place
        saved = self.cache["llm"].get(same, [])
        if number < len(saved):
            self.answered[same] = number + 1
            self.log(entry | {"ok": True, "reused": True})
            return LLMResult(**saved[number])

        try:
            result = await self.send(**request)
        except LLMError as err:
            daily = model in self.daily or (err.retry_after or 0) >= 3600
            self.log(entry | {"ok": False, "kind": "daily_limit" if daily else err.kind, "status": err.status})
            if daily:
                raise self.refuse("daily_limit") from None            # stop now: no wait, no retry, no light model
            if err.kind == "auth":
                raise self.refuse("bad_key") from None
            if model == self.strong:
                self.strong_failure = err.kind
            raise
        self.answered[same] = number + 1
        self.cache["llm"].setdefault(same, []).append(
            {"text": result.text, "model": result.model, "tokens_in": result.tokens_in, "tokens_out": result.tokens_out,
             "seconds": result.seconds, "finish_reason": result.finish_reason, "reasoning_tokens": result.reasoning_tokens})
        write_json(self.folder / "answers.json", self.cache)
        self.log(entry | {"ok": True, "seconds": result.seconds, "tokens_out": result.tokens_out, "finish": result.finish_reason})
        return result

    # ---------- web search ----------

    def search_for(self, ledger) -> "_Search":
        return _Search(self, self.searcher(ledger))

    # ---------- the database stand-in ----------

    @asynccontextmanager
    async def session(self):
        @asynccontextmanager
        async def begin():
            yield

        yield SimpleNamespace(begin=begin)

    def fake_repo(self) -> SimpleNamespace:
        async def ignore(*_args, **_kwargs):
            return None

        async def update_job(_session, _job_id, **fields):
            self.job.update(fields)

        async def save_graph(_session, _roadmap_id, graph, order):
            self.graph, self.order = graph, order

        return SimpleNamespace(
            update_job=update_job, save_graph=save_graph, set_roadmap_status=ignore, merge_plan=ignore, save_outline=ignore,
            save_details=ignore, save_learner_profile=ignore, save_market_snapshot=ignore, set_concept_priority=ignore, save_partial=ignore,
            load_latest_market_snapshot=ignore,               # no snapshot is shared between runs: 3 runs must be 3 runs
            format_error=real_repo.format_error, RoadmapHasWork=real_repo.RoadmapHasWork)

    # ---------- the run ----------

    def install(self):
        """Put the stand-ins in place; returns a function that puts the real things back."""
        import litellm

        async def no_web_used(_session, _user_id):
            return 0

        settings = self.settings.model_copy(update={"new_planner": self.planner == "new"})
        swaps = [(runner, "repo", self.fake_repo()), (runner, "quota_repo", SimpleNamespace(web_credits_today=no_web_used)),
                 (runner, "DbLedger", lambda *_a, **_k: MemoryLedger()), (runner, "get_settings", lambda: settings),
                 (runner, "market_search", lambda _factory, ledger=None: LimitedSearch(self.search_for(ledger or MemoryLedger()),
                                                                                       market_analyst.QUERIES)),
                 (runner, "get_embedder", lambda: self.embedder), (gateway, "_request", self.request), (structured, "_ask", self.ask),
                 (litellm, "acompletion", self.completion)]
        old = [(target, name, getattr(target, name)) for target, name, _ in swaps]
        variables = {name: os.environ.get(name) for name in ("STUDYGRAPH_ZERO_BUDGET", "STUDYGRAPH_TEST_FAIL_MODULE")}
        os.environ["STUDYGRAPH_ZERO_BUDGET"] = "supadata"                 # no transcript credit can be spent
        os.environ.pop("STUDYGRAPH_TEST_FAIL_MODULE", None)
        self.real_ask, self.real_completion = structured._ask, litellm.acompletion
        for target, name, value in swaps:
            setattr(target, name, value)

        def undo() -> None:
            for target, name, value in old:
                setattr(target, name, value)
            for name, value in variables.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value
        return undo

    async def run(self) -> tuple[str, str]:
        """Make this sitting. Returns (status, reason) and writes them into the try's record."""
        self.record["sittings"] = self.record.get("sittings", 0) + 1
        self.record.update(status=core.PAUSED, reason="interrupted")        # what stays if the process is killed
        self.save_state()
        remaining = DEADLINES[self.planner] - self.before
        if remaining <= 0:
            return self.end(core.UNFINISHED, "deadline")
        self.started = time.monotonic()
        undo = self.install()
        try:
            await runner.run_generate_job(job_id=uuid4(), roadmap_id=uuid4(), user_id="frozen-eval", intake=intake_for(self.subject),
                                          provider=PROVIDER, api_key=self.api_key, session_factory=self.session,
                                          deadline_seconds=remaining)
        finally:
            undo()
            self.record["seconds"] = self.elapsed()
            self.save_state()
        self.check_copy()                                       # a change during the last request: the plan is not accepted yet
        error = self.job.get("error")
        status, reason = core.outcome(self.stop, self.job.get("status"), real_repo.split_error(error)[0] if error else None)
        if status == core.FINISHED:
            self.save_plan()
        return self.end(status, reason)

    def end(self, status: str, reason: str) -> tuple[str, str]:
        self.record.update(status=status, reason=reason)
        self.save_state()
        return status, reason

    def save_plan(self) -> None:
        graph = self.graph
        write_json(self.folder / "plan.json", {
            "run": self.run_id, "order": self.order,
            "prerequisites": [[e.source, e.target] for e in graph.edges if e.kind == "prerequisite"],
            "concepts": [{"slug": c.slug, "title": c.title, "description": c.description, "key_terms": c.key_terms, "level": c.level,
                          "module": c.module} for c in graph.concepts]})


class _Search:
    """The real web search with the comparison's rules: saved results first, the credit limit, and the blocked sites."""

    def __init__(self, sitting: Sitting, inner) -> None:
        self.sitting, self.inner = sitting, inner

    async def search(self, query: str, max_results: int) -> list[SearchResult]:
        s = self.sitting
        s.check_copy()
        if s.stop:
            raise ProviderFailed("the run is stopped")
        if query in s.cache["search"]:
            return [SearchResult(**r) for r in s.cache["search"][query]]
        credits = getattr(self.inner, "credits", 1)
        if s.state.get("tavily_used", 0) + credits > core.TAVILY_CAP:
            s.stop = "tavily_limit"
            raise ProviderFailed("the comparison's web-search limit is reached")
        s.state["tavily_used"] = s.state.get("tavily_used", 0) + credits        # counted before sending: never over the limit
        s.save_state()
        try:
            results = await self.inner.search(query, max_results)
        except ProviderFailed:
            s.stop = "search_failed"                  # the app would go on without sources, and this run would not be comparable
            raise
        kept = [r for r in results if not core.is_blocked(r.url, s.sites)]
        s.cache["search"][query] = [r.model_dump() for r in kept]
        write_json(s.folder / "answers.json", s.cache)
        s.log({"step": "search", "model": "web", "ok": True, "results": len(kept), "blocked": len(results) - len(kept)})
        return kept


async def run_next(folder: Path, *, sites: set[str], send, searcher, settings, embedder, api_key: str, guard=lambda: [],
                   say=print) -> str:
    """Make runs in the fixed order until all 12 are settled or something stops it. Returns "complete", "stuck", "changed" or the
    status that stopped it."""
    state_file = folder / "state.json"
    state = read_json(state_file, {"tavily_used": 0, "runs": {}})

    def save_state() -> None:
        write_json(state_file, state)

    while True:
        found = core.next_try(state["runs"])
        if found is None:
            say("All 12 runs are settled. Next: packets.")
            return "complete"
        run_id, record = found
        if run_id.startswith("stuck:"):
            say(f"STOP: {run_id[6:]} fell back {core.MAX_TRIES} times. No further run is made until this is decided.")
            return "stuck"
        changed = guard()
        if changed:                                     # no new try is started in a copy that is not as recorded
            say(core.WHY_PAUSED["changed"])
            for line in changed:
                say(f"  {line}")
            return "changed"
        tries = state["runs"].setdefault(run_id, {"tries": []})["tries"]
        if record is None:
            record = {"n": len(tries) + 1, "seconds": 0.0, "sittings": 0}
            tries.append(record)
        say(f"{run_id}, try {record['n']}: " + ("continuing" if record["sittings"] else "starting"))
        sitting = Sitting(folder=folder / "runs" / run_id / f"try{record['n']}", state=state, save_state=save_state, run_id=run_id,
                          record=record, sites=sites, send=send, searcher=searcher, settings=settings, embedder=embedder, api_key=api_key,
                          guard=guard)
        status, reason = await sitting.run()
        say(f"{run_id}, try {record['n']}: {status}" + (f" ({reason})" if reason else "")
            + f", {record['seconds'] / 60:.1f} min in all, web-search credits used {state.get('tavily_used', 0)}/{core.TAVILY_CAP}")
        if status == core.FINISHED:
            continue
        if status == core.PAUSED:
            say(core.WHY_PAUSED.get(reason, core.WHY_PAUSED["interrupted"]))
            for line in sitting.changed:
                say(f"  {line}")
        elif status == core.FELL_BACK:
            say("This try does not count. Run the same command again later for a new one.")
        else:
            say("This run counts as unfinished and scores 0. Run the same command again for the next one.")
        return status
