"""
test_frozen_eval.py - the planner comparison, rehearsed with a fake model, a fake web search, made-up reference lists and made-up
verdicts. No network, no database, no real reference list is read. The frozen copy is a real Git worktree of a made-up repository.

The runs go through the real planning job, the real gateway and both real planners; only the request to the provider is faked.
"""
import asyncio
import csv
import json
import os
import subprocess

import httpx
import litellm
import pytest

from app.ingestion.embedder import FakeEmbedder
from app.ingestion.transcripts import ProviderFailed
from app.ingestion.websearch import SearchResult, TavilySearch
from app.llm import gateway
from app.llm.gateway import LLMError
from app.pipeline import runner
from app.settings import Settings, get_settings
from scripts import frozen_eval as tool
from scripts import frozen_eval_core as core
from scripts import frozen_eval_run as run
from scripts.eval_core import Gold
from tests.fakes_planner import FakeModel

STRONG = gateway.resolve_model("gemini", "strong")
LIGHT = gateway.resolve_model("gemini", "cheap")
SITES = {"answers.example"}
BLOCKED_URL = "https://www.answers.example/syllabus"
OPEN_URL = "https://jobs.example/opening"
SETTINGS = Settings(database_url="postgresql://x", supabase_url="http://x", tavily_api_key="not-a-key", _env_file=None)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", {name: [0.0] * len(w) for name, w in gateway.BACKOFF_SECONDS.items()})


class FakeSearch:
    credits = 1

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.broken = False

    async def search(self, query, max_results):
        self.queries.append(query)
        if self.broken:
            raise ProviderFailed("down")
        return [SearchResult(title="Reference syllabus", url=BLOCKED_URL, snippet="SECRET-ANSWER-SHEET"),
                SearchResult(title="A job opening", url=OPEN_URL, snippet="Truing wheels.")]


class World:
    """One comparison folder with its fakes. `fail(model, step, number)` may return an exception for the number-th request."""

    def __init__(self, folder) -> None:
        self.folder, self.model, self.search = folder, FakeModel(), FakeSearch()
        self.fail = lambda _model, _step, _number: None
        self.sent: list[tuple[str, str]] = []          # requests that reached the provider and were answered: (model, step)
        self.tried: list[tuple[str, str]] = []
        self.said: list[str] = []
        self.guard = lambda: []
        self.state = run.read_json(folder / "state.json", {"tavily_used": 0, "runs": {}})

    async def send(self, **request):
        step = run._step.get()
        self.tried.append((request["model"], step))
        error = self.fail(request["model"], step, len(self.tried))
        if error is not None:
            raise error
        result = await self.model.request(**request)
        self.sent.append((request["model"], step))
        return result

    def arguments(self) -> dict:
        return {"sites": SITES, "send": self.send, "searcher": lambda _ledger: self.search, "settings": SETTINGS,
                "embedder": FakeEmbedder(), "api_key": "not-a-key", "guard": self.guard}

    def sit(self, run_id: str) -> tuple[str, str]:
        """One sitting of the last try of one run, outside the fixed order."""
        tries = self.state["runs"].setdefault(run_id, {"tries": []})["tries"]
        if not tries or tries[-1]["status"] == core.FELL_BACK:
            tries.append({"n": len(tries) + 1, "seconds": 0.0, "sittings": 0})
        record = tries[-1]
        sitting = run.Sitting(folder=self.folder / "runs" / run_id / f"try{record['n']}", state=self.state,
                              save_state=lambda: run.write_json(self.folder / "state.json", self.state), run_id=run_id, record=record,
                              **self.arguments())
        return asyncio.run(sitting.run())

    def next(self) -> str:
        result = asyncio.run(run.run_next(self.folder, say=self.said.append, **self.arguments()))
        self.state = run.read_json(self.folder / "state.json", self.state)
        return result

    def log(self, run_id: str, number: int = 1) -> list[dict]:
        return run.read_log(self.folder / "runs" / run_id / f"try{number}")

    def plan(self, run_id: str, number: int = 1) -> dict:
        return run.read_json(self.folder / "runs" / run_id / f"try{number}" / "plan.json")


def daily() -> LLMError:
    return LLMError("limit", "rate_limit", retry_after=40000)


def busy() -> LLMError:
    return LLMError("busy", "unavailable", status=503)


# ---------- the rules ----------

def test_the_compared_models_are_named_exactly_not_by_a_moving_name():
    """The freeze records model names only: a "latest" name could be moved to another model in the middle of the comparison."""
    models = gateway.load_models()[run.PROVIDER]
    assert not [models[tier] for tier in ("cheap", "strong") if "latest" in models[tier]]

def test_the_planners_take_turns_and_each_gets_three_runs_of_each_subject():
    ids = core.run_ids()
    planners = [core.run_parts(i)[1] for i in ids]
    assert len(ids) == len(set(ids)) == 12 and planners == ["old", "new"] * 6
    for subject in core.SUBJECTS:
        for planner in core.PLANNERS:
            assert sum(core.run_parts(i)[:2] == (subject, planner) for i in ids) == 3


def test_next_try_continues_a_pause_repeats_a_fall_back_and_stops_after_three():
    first, second = core.run_ids()[:2]
    paused = {"n": 1, "status": core.PAUSED}
    assert core.next_try({}) == (first, None)
    assert core.next_try({first: {"tries": [paused]}}) == (first, paused)
    assert core.next_try({first: {"tries": [{"status": core.FELL_BACK}]}}) == (first, None)
    assert core.next_try({first: {"tries": [{"status": core.FELL_BACK}] * 3}}) == (f"stuck:{first}", None)
    for status in (core.FINISHED, core.UNFINISHED):
        assert core.next_try({first: {"tries": [{"status": status}]}}) == (second, None)
    assert core.next_try({i: {"tries": [{"status": core.FINISHED}]} for i in core.run_ids()}) is None


def test_outcome_counts_only_what_is_the_planners_own():
    assert core.outcome("", "done", None) == (core.FINISHED, "")
    assert core.outcome(core.FELL_BACK, "failed", "stopped")[0] == core.FELL_BACK
    assert core.outcome("daily_limit", "failed", "stopped") == (core.PAUSED, "daily_limit")
    for kind in ("deadline", "unavailable", "bad_output", "truncated", "rate_limit"):
        assert core.outcome("", "failed", kind) == (core.UNFINISHED, kind)
    for kind in ("connection", "internal", "auth", None):
        assert core.outcome("", "failed", kind)[0] == core.PAUSED


def test_the_blocker_takes_whole_sites_from_addresses_and_bare_names():
    text = ("Sources: [a](https://www.school.edu/course/os?x=1), <https://db.example.org/docs/16/indexes.html>, book.example.com/ch1\n"
            "Files: os.json, README.md, e.g. this.")
    sites = core.blocked_sites(text)
    assert sites == {"school.edu", "db.example.org", "book.example.com"}
    for url in ("https://school.edu/other", "http://www.db.example.org/docs/9.6/indexes-intro.html", "https://m.book.example.com/x", "?"):
        assert core.is_blocked(url, sites)
    for url in ("https://example.org/", "https://notschool.edu/", "https://jobs.example/opening"):
        assert not core.is_blocked(url, sites)


def test_a_strong_step_answered_by_the_light_model_is_seen_in_the_log():
    good = [{"step": "Editor", "model": STRONG, "ok": True}, {"step": "TopicList Brakes", "model": LIGHT, "ok": True},
            {"step": "Editor", "model": LIGHT, "ok": False, "refused": "daily_limit"}]
    assert not core.strong_step_answered_by_another(good, STRONG)
    assert core.strong_step_answered_by_another(good + [{"step": "ConceptOutline", "model": LIGHT, "ok": True}], STRONG)


# ---------- one run ----------

@pytest.mark.parametrize("planner", core.PLANNERS)
def test_a_run_finishes_without_the_database_and_without_the_blocked_pages(tmp_path, planner):
    world = World(tmp_path)
    real_repo, real_request = runner.repo, gateway._request
    assert world.sit(f"os-{planner}-1") == (core.FINISHED, "")
    assert runner.repo is real_repo and gateway._request is real_request            # everything is put back
    assert "STUDYGRAPH_ZERO_BUDGET" not in os.environ
    prompts = " ".join(r["user"] for r in world.model.requests)
    assert "Truing wheels." in prompts and "SECRET-ANSWER-SHEET" not in prompts
    assert BLOCKED_URL not in (tmp_path / "runs" / f"os-{planner}-1" / "try1" / "answers.json").read_text(encoding="utf-8")
    assert world.state["tavily_used"] == 2 and len(world.search.queries) == 2
    strong_steps = [step.split()[0] for model, step in world.sent if model == STRONG]
    assert strong_steps == (["ConceptOutline"] if planner == "old" else ["AreaList", "Editor"])
    plan = world.plan(f"os-{planner}-1")
    assert plan["concepts"] and sorted(plan["order"]) == sorted(c["slug"] for c in plan["concepts"])


@pytest.mark.parametrize("planner", core.PLANNERS)
def test_the_real_search_class_works_while_transcript_credits_are_refused(tmp_path, planner):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"results": [{"title": "A job opening", "url": OPEN_URL, "content": "Truing wheels."},
                                                     {"title": "Reference", "url": BLOCKED_URL, "content": "SECRET-ANSWER-SHEET"}]})

    world = World(tmp_path)
    searches = lambda ledger: TavilySearch("not-a-key", ledger, http=httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    world.arguments = lambda: World.arguments(world) | {"searcher": searches}
    assert world.sit(f"sql-{planner}-1") == (core.FINISHED, "")
    prompts = " ".join(r["user"] for r in world.model.requests)
    assert len(sent) == 2 and "Truing wheels." in prompts and "SECRET-ANSWER-SHEET" not in prompts


@pytest.mark.parametrize("planner", core.PLANNERS)
@pytest.mark.parametrize("how", ["daily limit", "killed"])
def test_a_run_stopped_at_any_request_goes_on_without_asking_anything_twice(tmp_path, planner, how):
    run_id = f"os-{planner}-1"
    whole = World(tmp_path / "whole")
    whole.sit(run_id)
    for number in range(1, len(whole.sent) + 1):
        world = World(tmp_path / str(number))
        error = daily() if how == "daily limit" else KeyboardInterrupt()
        world.fail = lambda _model, _step, n, at=number, error=error: error if n == at else None
        if how == "killed":
            with pytest.raises(KeyboardInterrupt):
                world.sit(run_id)
            assert world.state["runs"][run_id]["tries"][-1]["status"] == core.PAUSED
        else:
            assert world.sit(run_id) == (core.PAUSED, "daily_limit"), number
        world.fail = lambda *_: None
        assert world.sit(run_id) == (core.FINISHED, ""), number
        record = world.state["runs"][run_id]["tries"]
        assert len(record) == 1 and record[0]["sittings"] == 2
        assert sorted(world.sent) == sorted(whole.sent), number              # the same answers were paid for, each once
        assert world.plan(run_id)["order"] == whole.plan(run_id)["order"]
        assert world.state["tavily_used"] == 2 and len(world.search.queries) == 2


def test_a_wrong_answer_is_replayed_with_its_repair(tmp_path):
    whole = World(tmp_path)
    asked = {"links": 0}

    def script(step, _user):
        if step == "links":
            asked["links"] += 1
            return "wrong" if asked["links"] <= 2 else None          # the answer and its repair are wrong; the second try is right

    whole.model.script = script
    whole.fail = lambda _model, step, _n: daily() if step == "Editor" else None
    assert whole.sit("os-new-1") == (core.PAUSED, "daily_limit")
    before = len(whole.sent)
    whole.fail = lambda *_: None
    assert whole.sit("os-new-1") == (core.FINISHED, "")
    assert asked["links"] == 3 and "Needs" not in [step for _, step in whole.sent[before:]]


# ---------- strong steps ----------

@pytest.mark.parametrize("run_id,step,error", [("os-old-1", "ConceptOutline", busy()), ("os-new-1", "AreaList", busy()),
                                               ("os-new-1", "Editor", LLMError("slow", "timeout"))])
def test_a_strong_step_with_no_answer_spoils_the_try_and_the_light_model_is_not_asked(tmp_path, run_id, step, error):
    world = World(tmp_path)
    world.fail = lambda model, asked, _n: error if model == STRONG and asked == step else None
    assert world.sit(run_id)[0] == core.FELL_BACK
    assert (LIGHT, step) not in world.tried
    assert not core.strong_step_answered_by_another(world.log(run_id), STRONG)


def test_a_dropped_connection_at_a_strong_step_is_a_pause_not_a_fall_back(tmp_path):
    for run_id, step in (("os-old-1", "ConceptOutline"), ("os-new-1", "AreaList")):
        world = World(tmp_path / run_id)
        world.fail = lambda model, _s, _n: LLMError("down", "connection") if model == STRONG else None
        assert world.sit(run_id)[0] == core.PAUSED
        assert (LIGHT, step) not in world.tried


def test_a_daily_limit_of_the_strong_model_pauses_and_is_no_try_lost(tmp_path):
    world = World(tmp_path)
    world.fail = lambda model, _s, _n: daily() if model == STRONG else None
    assert world.sit("os-new-1") == (core.PAUSED, "daily_limit")
    assert [m for m, _ in world.tried].count(STRONG) == 1 and (LIGHT, "AreaList") not in world.tried


def test_the_daily_limit_is_read_from_the_providers_words(tmp_path, monkeypatch):
    calls = []

    async def provider(**kwargs):
        calls.append(kwargs["model"])
        raise litellm.RateLimitError(message='quotaId "GenerateRequestsPerDayPerProject" retry in 3s', llm_provider="gemini",
                                     model=kwargs["model"])

    monkeypatch.setattr(litellm, "acompletion", provider)
    world = World(tmp_path)
    world.send = gateway._request                    # the real request code, over a fake provider
    assert world.sit("os-old-1") == (core.PAUSED, "daily_limit")
    assert calls == [LIGHT] and litellm.acompletion is provider


def test_three_fallen_tries_stop_everything_until_a_person_decides(tmp_path):
    world = World(tmp_path)
    world.fail = lambda model, _s, _n: busy() if model == STRONG else None
    for number in (1, 2, 3):
        assert world.next() == core.FELL_BACK
        assert [t["n"] for t in world.state["runs"]["os-old-1"]["tries"]] == list(range(1, number + 1))
    assert sum(step == "LearnerProfile" for _, step in world.sent) == 3              # a new try starts from nothing
    before = len(world.tried)
    assert world.next() == "stuck" and len(world.tried) == before
    assert "os-old-1" in world.said[-1] and list(world.state["runs"]) == ["os-old-1"]


# ---------- unfinished runs and limits ----------

def test_a_run_the_app_would_fail_counts_as_unfinished_and_is_not_repeated(tmp_path):
    world = World(tmp_path)
    world.fail = lambda _m, step, _n: busy() if step == "ModuleDetails" else None
    assert world.next() == core.UNFINISHED
    world.fail = lambda *_: None
    world.next()
    assert [t["status"] for t in world.state["runs"]["os-old-1"]["tries"]] == [core.UNFINISHED]


def test_the_time_limit_is_counted_over_all_sittings(tmp_path):
    world = World(tmp_path)
    world.state["runs"]["os-old-1"] = {"tries": [{"n": 1, "seconds": run.DEADLINES["old"], "sittings": 1, "status": core.PAUSED,
                                                  "reason": "daily_limit"}]}
    assert world.sit("os-old-1") == (core.UNFINISHED, "deadline") and not world.tried

    world = World(tmp_path / "slow")
    world.state["runs"]["os-old-1"] = {"tries": [{"n": 1, "seconds": run.DEADLINES["old"] - 0.3, "sittings": 1, "status": core.PAUSED,
                                                  "reason": "daily_limit"}]}

    async def slow(**_request):
        await asyncio.sleep(5)

    world.send = slow
    assert world.sit("os-old-1") == (core.UNFINISHED, "deadline")


def test_the_web_search_limit_is_never_passed(tmp_path):
    world = World(tmp_path)
    world.state["tavily_used"] = core.TAVILY_CAP - 1
    assert world.sit("os-old-1") == (core.PAUSED, "tavily_limit")
    assert world.state["tavily_used"] == core.TAVILY_CAP and len(world.search.queries) == 1
    assert world.sit("os-old-1") == (core.PAUSED, "tavily_limit") and len(world.search.queries) == 1


def test_a_failed_search_pauses_instead_of_planning_without_sources(tmp_path):
    world = World(tmp_path)
    world.search.broken = True
    assert world.sit("os-old-1") == (core.PAUSED, "search_failed")
    assert [step for _, step in world.sent] == ["LearnerProfile"]
    world.search.broken = False
    assert world.sit("os-old-1") == (core.FINISHED, "")
    assert [step for _, step in world.sent].count("LearnerProfile") == 1


# ---------- freezing ----------

def gold_folder(folder):
    """Made-up reference lists and a made-up page of sources."""
    folder.mkdir(parents=True, exist_ok=True)
    words = ["spoke", "chain", "pad", "rim", "cog", "lever"]
    for subject in core.SUBJECTS:
        concepts = [{"id": f"zz-{subject}-{word}", "name": f"Made-up {word} idea", "description": f"About the {word}.",
                     "tier": "core" if n < 3 else "extended"} for n, word in enumerate(words)]
        (folder / f"{subject}.json").write_text(json.dumps({"concepts": concepts}), encoding="utf-8")
    (folder / "README.md").write_text(f"Sources: {BLOCKED_URL}\n", encoding="utf-8")
    return folder


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args], cwd=root,
                   check=True, capture_output=True)


MODEL_FILE = "backend/.cache/fastembed/made-up/snapshots/one/model.onnx"
PROMPT = "backend/config/prompts/planner_areas.md"


def commit(root, message="more"):
    git(root, "add", "-A")
    git(root, "commit", "-qm", message, "--allow-empty")


def repository(tmp_path, monkeypatch):
    """A made-up main folder and a frozen copy of it, made the way the plan's steps make it. Returns (main, copy)."""
    main, copy = tmp_path / "main", tmp_path / "copy"
    files = {".gitignore": b"backend/.cache/\n.env\n.env.dev\n", PROMPT: b"Plan.\r\n", "backend/app/made_up.py": b"VALUE = 1\n",
             "backend/requirements.lock": b"made-up==1.0\n", "notes.txt": b"Not part of the planner.\n"}
    for name, content in files.items():
        (main / name).parent.mkdir(parents=True, exist_ok=True)
        (main / name).write_bytes(content)
    gold_folder(main / "evals" / "gold")
    git(main, "init", "-q")
    git(main, "config", "core.autocrlf", "true")
    commit(main, "one")
    git(main, "worktree", "add", "--detach", str(copy))
    (copy / MODEL_FILE).parent.mkdir(parents=True)
    (copy / MODEL_FILE).write_bytes(b"weights")
    monkeypatch.setattr(tool, "interpreter_folder", lambda: (copy / "backend" / ".venv").resolve())
    return main, copy


def frozen(tmp_path, monkeypatch):
    """(main, copy, output folder, check): a frozen copy and the check that a run makes of it."""
    main, copy = repository(tmp_path, monkeypatch)
    out, gold = tmp_path / "out", copy / "evals" / "gold"
    tool.freeze(out, root=copy, gold_dir=gold)
    return main, copy, out, lambda: tool.guard(out, root=copy, gold_dir=gold)


def test_the_record_is_made_only_in_a_proper_copy(tmp_path, monkeypatch):
    main, copy = repository(tmp_path, monkeypatch)
    out, gold = tmp_path / "out", copy / "evals" / "gold"

    def refused(words, root=copy):
        with pytest.raises(SystemExit, match=words):
            tool.freeze(out, root=root, gold_dir=root / "evals" / "gold")
        assert not (out / "frozen.json").exists()

    refused("this is the main folder", root=main)
    (copy / "backend" / ".env").write_text("X=1", encoding="utf-8")
    refused("no settings file and no key")
    (copy / "backend" / ".env").unlink()
    git(copy, "checkout", "-q", "-b", "side")
    refused("follows a branch")
    git(copy, "checkout", "-q", "--detach")
    with monkeypatch.context() as other:
        other.setattr(tool, "interpreter_folder", lambda: (main / "backend" / ".venv").resolve())
        refused("not the copy's own")
    (copy / "notes.txt").write_text("changed", encoding="utf-8")
    refused("Commit first")
    git(copy, "checkout", "-q", "notes.txt")
    (copy / MODEL_FILE).unlink()
    refused("embedding model is not in the copy")
    (copy / MODEL_FILE).write_bytes(b"weights")

    with pytest.raises(SystemExit, match="Nothing is frozen"):
        tool.check_frozen(out, root=copy, gold_dir=gold)
    record = tool.freeze(out, root=copy, gold_dir=gold)
    assert record["commit"] == tool.git(main, "rev-parse", "HEAD")
    assert record["settings"]["prompts"]["new"] == ["planner_areas.md"] and record["settings"]["blocked_sites"] == 1
    assert record["settings"]["models"]["strong"] == STRONG and MODEL_FILE in record["files"]
    assert record["packages"]["litellm"] and record["packages"]["python"] and len(record["packages"]) > 20      # all of them
    assert "answers.example" not in (out / "frozen.json").read_text(encoding="utf-8")
    tool.check_frozen(out, root=copy, gold_dir=gold)
    with pytest.raises(SystemExit, match="already exists"):
        tool.freeze(out, root=copy, gold_dir=gold)


def test_work_in_the_main_folder_is_not_seen_and_every_change_in_the_copy_is(tmp_path, monkeypatch):
    main, copy, out, check = frozen(tmp_path, monkeypatch)
    assert check() == []

    (main / "backend" / "app" / "made_up.py").write_text("VALUE = 2\n", encoding="utf-8")
    (main / "backend" / "requirements.lock").write_text("made-up==2.0\n", encoding="utf-8")
    (main / "backend" / "migration.sql").write_text("create table made_up ();", encoding="utf-8")
    commit(main)
    (main / "backend" / ".env").write_text("DATABASE_URL=changed", encoding="utf-8")
    assert check() == []

    def seen(*words):
        found = "; ".join(check())
        assert all(word in found for word in words), found
        git(copy, "checkout", "-q", "--force", "--detach", first)
        git(copy, "clean", "-qfd")
        (copy / MODEL_FILE).write_bytes(b"weights")
        (copy / "backend" / ".env").unlink(missing_ok=True)
        assert check() == []

    first = tool.git(copy, "rev-parse", "HEAD")
    (copy / PROMPT).write_bytes(b"Plan.\n")                  # even other line endings: nothing in the copy is to be written
    seen("not committed in the copy")
    (copy / PROMPT).write_text("Plan more.", encoding="utf-8")
    seen(f"file changed: {PROMPT}")
    (copy / "backend" / "config" / "prompts" / "planner_extra.md").write_text("x", encoding="utf-8")
    seen("file added: backend/config/prompts/planner_extra.md")
    (copy / "backend" / "app" / "made_up.py").unlink()
    seen("file removed: backend/app/made_up.py")
    (copy / "notes.txt").write_text("changed", encoding="utf-8")         # not a planner file, but the copy is no longer the commit
    seen("not committed in the copy", "notes.txt")
    commit(copy, "in the copy")
    seen("commit ", "recorded " + first[:7])
    (copy / MODEL_FILE).write_bytes(b"other weights")
    seen(f"file changed: {MODEL_FILE}")
    (copy / "backend" / ".env").write_text("X=1", encoding="utf-8")
    seen("no settings file")

    packages = tool.installed_packages()
    for now, words in ((packages | {"httpx": "0.0.1"}, "package httpx: 0.0.1"), (packages | {"made-up": "1"}, "package made-up: 1"),
                       ({k: v for k, v in packages.items() if k != "idna"}, "package idna: not installed")):
        with monkeypatch.context() as other:
            other.setattr(tool, "installed_packages", lambda now=now: now)
            assert words in "; ".join(check())
    with monkeypatch.context() as other:
        other.setitem(gateway.TIMEOUTS, "strong", 1.0)
        assert check() == ["setting changed: model_timeouts"]
    (copy / "evals" / "gold" / "README.md").unlink()
    assert check() == ["the copy cannot be checked (Refused)"]


def test_a_commit_in_the_main_folder_does_not_stop_a_running_test_and_a_change_in_the_copy_does(tmp_path, monkeypatch):
    main, copy, out, check = frozen(tmp_path, monkeypatch)
    for name in ("DATABASE_URL", "SUPABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)                 # no settings file here, as in the copy: a planner that asked for one would fail
    get_settings.cache_clear()
    world = World(out)
    world.guard = check

    def meddle(_model, _step, number):
        if number == 2:                          # while the first run is under way
            (main / "backend" / "app" / "made_up.py").write_text("VALUE = 2\n", encoding="utf-8")
            commit(main)
        if number == 4:
            (copy / PROMPT).write_text("Plan more.", encoding="utf-8")

    world.fail = meddle
    assert world.next() == core.PAUSED
    assert len(world.tried) == 4                 # the commit stopped nothing; after the change nothing was sent
    assert world.state["runs"]["os-old-1"]["tries"][-1]["reason"] == "changed"
    assert any(PROMPT in line for line in world.said) and world.log("os-old-1")[-1]["refused"] == "changed"
    assert world.next() == "changed" and len(world.tried) == 4

    (copy / PROMPT).write_bytes(b"Plan.\r\n")

    def go_on(_model, step, _number):
        if step == "LearnerProfile":             # the second run begins: enough is shown
            return daily()
        commit(main)

    world.fail = go_on
    assert world.next() == core.PAUSED
    first = world.state["runs"]["os-old-1"]["tries"]
    assert [(t["status"], t["sittings"]) for t in first] == [(core.FINISHED, 2)]
    assert world.state["runs"]["os-new-1"]["tries"][-1]["reason"] == "daily_limit"
    assert [step for _, step in world.sent].count("LearnerProfile") == 1


def test_a_change_during_the_last_request_or_before_a_search_is_not_accepted(tmp_path):
    whole = World(tmp_path / "whole")
    whole.sit("os-old-1")
    last = len(whole.tried)

    world = World(tmp_path / "last")
    found: list[str] = []
    world.guard = lambda: found
    world.fail = lambda _model, _step, n: found.append("file changed: made up") if n == last else None
    assert world.sit("os-old-1") == (core.PAUSED, "changed") and world.plan("os-old-1") is None
    found.clear()
    assert world.sit("os-old-1") == (core.FINISHED, "") and len(world.tried) == last       # nothing was asked twice

    world = World(tmp_path / "search")
    found = []
    world.guard = lambda: found
    world.fail = lambda _model, step, _n: found.append("changed") if step == "LearnerProfile" else None
    assert world.sit("os-old-1") == (core.PAUSED, "changed")
    assert world.search.queries == [] and world.state["tavily_used"] == 0


def test_the_keys_are_read_where_they_are_and_the_run_gets_no_database(tmp_path, monkeypatch):
    main = tmp_path / "main"
    (main / "backend").mkdir(parents=True)
    with pytest.raises(SystemExit, match="GEMINI_API_KEY is not set"):
        tool.read_keys(main)
    (main / "backend" / ".env.dev").write_text("GEMINI_API_KEY='made-up-model-key'  \n", encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="TAVILY_API_KEY is not set") as refusal:
        tool.read_keys(main)
    assert "made-up" not in str(refusal.value)
    (main / "backend" / ".env").write_text("DATABASE_URL=postgresql://real\nTAVILY_API_KEY=made-up-search-key # mine\n", encoding="utf-8")
    assert tool.read_keys(main) == ("made-up-model-key", "made-up-search-key")
    assert "GEMINI_API_KEY" not in os.environ or os.environ["GEMINI_API_KEY"] != "made-up-model-key"

    class Embedder(FakeEmbedder):
        def __init__(self, cache_dir):
            super().__init__()
            used["cache"] = cache_dir

    used: dict = {}

    async def run_next(folder, **kwargs):
        used.update(kwargs)

    monkeypatch.setattr(tool, "main_folder_of", lambda _root: main)
    monkeypatch.setattr(tool, "run_next", run_next)
    monkeypatch.setattr(tool, "set_up_log", lambda _folder, hidden: used.update(hidden=hidden))
    monkeypatch.setattr("app.ingestion.embedder.FastEmbedder", Embedder)
    asyncio.run(tool.run_command(tmp_path / "out"))
    assert used["api_key"] == "made-up-model-key" and used["hidden"] == ["made-up-model-key", "made-up-search-key"]
    assert used["settings"].tavily_api_key == "made-up-search-key" and "real" not in used["settings"].database_url
    assert used["settings"].database_url.endswith("@127.0.0.1:1/unused") and used["cache"] == tool.ROOT / tool.EMBEDDER_CACHE


def test_the_blocked_sites_can_be_checked_by_eye(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(tool, "GOLD_DIR", gold_folder(tmp_path / "gold"))
    tool.main(["sites"])
    assert capsys.readouterr().out == "answers.example\n"
    with pytest.raises(SystemExit):
        tool.main(["run"])


def test_the_output_folder_must_be_outside_the_repository(tmp_path, capsys):
    with pytest.raises(SystemExit, match="outside the repository"):
        tool.main(["status", "--folder", str(tool.ROOT / "evals" / "results")])
    tool.main(["status", "--folder", str(tmp_path)])
    assert capsys.readouterr().out.count("not started") == 12


# ---------- judging and scoring ----------

KEY = {"concepts": {"A1": "a", "A2": "b", "A3": "c", "A4": "d"}, "gold": {"G1": "zz-one", "G2": "zz-two"}}


def test_a_reply_is_read_through_citation_marks_and_code_fences():
    text = ("```\nPART 1\ngold_id,roadmap,reason\nG1,A2,\"teaches it, well\" \ue200cite\ue202turn0\ue201\n**G2**,NONE,no【1†x】\n"
            "PART 2\nA4,off topic :contentReference[oaicite:0]{index=0}\nPART 3\nA1, A3\nA3,A2\n```")
    answer = core.parse_answer(text, KEY)
    assert answer["match"] == {"G1": "A2", "G2": None} and answer["off"] == {"A4"}
    assert core.repeats_to_remove(answer["repeats"]) == 2
    empty = core.parse_answer("PART 1\nG1,A1,x\nG2,A1,x\nPART 2\nNONE\nPART 3\nNONE.", KEY)
    assert not empty["off"] and not empty["repeats"]


def test_a_bad_reply_is_refused_without_repeating_its_words():
    with pytest.raises(ValueError) as error:
        core.parse_answer("PART 1\nG1,Zebra,secret words\nPART 2\nA9,secret\n", KEY)
    message = str(error.value)
    assert "line 2" in message and "PART 3 is missing" in message and "0 of 2" in message
    assert "Zebra" not in message and "secret" not in message


def test_a_packet_hides_the_gold_ids_and_their_order():
    gold = [Gold(f"zz-{n}", f"Name {n}", (), "d", "core" if n < 5 else "extended") for n in range(10)]
    concepts = [{"slug": f"s{n}", "title": f"Title {n}", "description": "d", "key_terms": ["k"]} for n in range(3)]
    text, key = core.build_packet("Operating Systems", concepts, gold, seed=1)
    assert "zz-" not in text and "core" not in text and "extended" not in text
    assert list(key["gold"].values()) != [g.id for g in gold] and sorted(key["gold"].values()) == sorted(g.id for g in gold)
    assert key["concepts"] == {"A1": "s0", "A2": "s1", "A3": "s2"} and "### A3. Title 2" in text


def results(**changed) -> dict:
    """12 runs in which the new planner passes, with the given fields replaced: run id with _ for - -> fields."""
    out = {}
    for run_id in core.run_ids():
        new = core.run_parts(run_id)[1] == "new"
        out[run_id] = {"finished": True, "core_matched": 10, "core_gold": 20, "full_matched": 20 + new, "full_gold": 40, "violations": 0}
        out[run_id] |= changed.get(run_id.replace("-", "_"), {})
    return out


def test_the_pass_rule():
    assert core.pass_rule(results())["passed"]                                       # core equal and full higher is enough
    failed = lambda r: [x["rule"] for x in core.pass_rule(r)["rules"] if not x["passed"]]
    assert failed(results(os_new_1={"core_matched": 9})) == ["Operating Systems: mean core recall of the new planner at least equal"]
    assert failed(results(sql_new_1={"full_matched": 17})) == ["SQL and database indexing: mean full recall of the new planner higher"]
    assert len(failed(results(os_new_2={"violations": 1}))) == 1
    one = {"finished": False, "core_matched": 0, "full_matched": 0}
    assert "at least 5 of 6 runs of the new planner finish in time" not in failed(results(os_new_1=one))
    assert "at least 5 of 6 runs of the new planner finish in time" in failed(results(os_new_1=one, sql_new_1=one))
    with pytest.raises(ValueError):
        core.pass_rule({k: v for k, v in results().items() if k != "os-new-1"})


def reply(packet_text: str, key: dict, *, off: str = "NONE", first: str | None = None) -> str:
    """A made-up judge: a reference concept goes to the first roadmap concept whose title holds its word."""
    titles = dict(line[4:].split(". ", 1) for line in packet_text.splitlines() if line.startswith("### A"))
    lines = ["PART 1"]
    for number, gold_id in key["gold"].items():
        word = gold_id.rsplit("-", 1)[1]
        chosen = next((a for a, title in titles.items() if word in title.lower().split()), "NONE")
        if first and number == "G1":
            chosen = first
        lines.append(f"{number},{chosen},made up")
    return "\n".join(lines + ["PART 2", off, "PART 3", "A1,A2"])


def test_a_whole_rehearsal_from_the_first_run_to_the_report(tmp_path):
    world = World(tmp_path / "out")
    gold = gold_folder(tmp_path / "gold")
    with pytest.raises(SystemExit, match="Not all 12"):
        tool.packets(world.folder, gold_dir=gold)
    assert world.next() == "complete"
    assert [t["status"] for r in world.state["runs"].values() for t in r["tries"]] == [core.FINISHED] * 12
    assert world.state["tavily_used"] == 24 and list(world.state["runs"]) == core.run_ids()

    assert tool.packets(world.folder, gold_dir=gold, seed=3) == 12
    with pytest.raises(SystemExit, match="exist already"):
        tool.packets(world.folder, gold_dir=gold)
    judging = world.folder / "judging"
    key = run.read_json(judging / "key.json")
    assert [key[f"P{n:02d}"]["run"] for n in range(1, 13)] != core.run_ids()
    for name, entry in key.items():
        text = (judging / "packets" / f"{name}.txt").read_text(encoding="utf-8")
        low = text.lower()
        assert entry["run"] not in low and "planner" not in low and "zz-" not in low and "module" not in low
    with pytest.raises(SystemExit, match="P01.txt is missing"):
        tool.score(world.folder, gold_dir=gold)

    for name, entry in key.items():
        text = (judging / "packets" / f"{name}.txt").read_text(encoding="utf-8")
        for judge in core.JUDGES:
            different = "A2" if (name, judge) == ("P01", "judge-b") else None
            (judging / "answers" / judge / f"{name}.txt").write_text(reply(text, entry, off="A1,made up", first=different),
                                                                      encoding="utf-8")
    with pytest.raises(SystemExit, match="not decided") as refusal:
        tool.score(world.folder, gold_dir=gold)
    assert "Made-up" not in str(refusal.value)
    path = judging / "decisions.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig", newline="")))
    assert len(rows) == 1 and rows[0]["packet"] == "P01" and "Made-up" in (judging / "disagreements.txt").read_text(encoding="utf-8")
    rows[0]["decision"] = "none"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    rule = tool.score(world.folder, gold_dir=gold)
    saved = run.read_json(world.folder / "results.json")
    assert len(saved["runs"]) == 12 and saved["rule"] == rule and len(rule["rules"]) == 6
    disputed = key["P01"]["run"]
    assert {r: v["judges_agreed"] for r, v in saved["runs"].items()} == {r: 5 if r == disputed else 6 for r in core.run_ids()}
    new_run = next(r for r in core.run_ids() if "-new-" in r and r != disputed)
    old_run = next(r for r in core.run_ids() if "-old-" in r and r != disputed)
    one, old = saved["runs"][new_run], saved["runs"][old_run]
    assert old["concepts"] == 30 and one["concepts"] == len(world.plan(new_run)["concepts"])
    # the made-up judges find the reference words only in the new planner's titles, so it passes every rule
    assert rule["passed"] and (one["core_matched"], one["full_matched"]) == (3, 6) and (old["core_matched"], old["full_matched"]) == (0, 0)
    assert one["off_subject"] == 1 and one["repeats"] == 1 and one["violations"] == 0
    assert one["off_subject_share"] == round(1 / one["concepts"], 3)
    report = (world.folder / "results.md").read_text(encoding="utf-8")
    assert all(run_id in report for run_id in core.run_ids()) and "**The new planner PASSED.**" in report
    assert "Made-up" not in report and "zz-" not in report
