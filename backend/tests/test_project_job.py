"""
test_project_job.py - the whole project job with a fake model and made-up GitHub answers, above all the hostile cases.
"""
import asyncio
from uuid import uuid4

import pytest

from app.algorithms import claims
from app.db import project_repo
from app.ingestion.embedder import FakeEmbedder
from app.pipeline import project_runner
from tests.fakes_projects import BAD_ANSWER, COMMIT, FAKE_KEY, FILES, NAME, OWNER, FakeGitHub, FakeModel, FakeStore


def run(store: FakeStore, hub: FakeGitHub, *, chain: str | None = None) -> dict:
    store.job = {}
    asyncio.run(project_runner.run_project_job(
        job_id=uuid4(), roadmap_id=store.roadmap_id, project_id=store.id, user_id=store.user_id, provider="gemini", api_key="sk-learner-key",
        chain=chain, session_factory=store.factory, client=hub.client(), embedder=FakeEmbedder()))
    return store.job


def setup(monkeypatch, **kwargs) -> tuple[FakeStore, FakeModel, FakeGitHub]:
    store, model = FakeStore(**kwargs), FakeModel()
    store.install(monkeypatch, model)
    return store, model, FakeGitHub()


def test_a_project_gets_six_chains_of_five_in_eight_model_calls(monkeypatch):
    store, model, hub = setup(monkeypatch)
    job = run(store, hub)
    assert job["status"] == "done", job
    assert [r["step"] for r in model.requests] == ["FindingsAnswer", "ReasonCheckAnswer"] + ["QuestionsAnswer"] * 6
    assert len(store.rows) == 30 and {r["chain"] for r in store.rows} == set(("theory", "decisions", "alternatives", "breaks", "scale", "testing"))
    assert store.project["commit_sha"] == COMMIT
    assert job["counts"]["github_requests"] == 3 + 4 + 1          # repo, commit, file list, then one per file read
    assert job["counts"]["llm_calls"] == 8 and job["counts"]["strong_calls"] == 0


def test_only_real_quotes_are_kept_and_reasons_need_words_that_say_why(monkeypatch):
    store, _model, hub = setup(monkeypatch)
    job = run(store, hub)
    found = {f.id: f for f in store.project["findings"].findings}
    assert [f.name for f in found.values()] == ["FAISS", "Caching", "FAISS for vector search", "An in-memory cache", "Chunks of 800 characters"]
    assert found["d1"].reason.file == "README.md" and found["d1"].reason.start == 6
    assert found["d2"].reason is None and found["d3"].reason is None          # an invented reason, and one that only shows the value
    assert job["counts"]["quotes_dropped"] == 2                              # the Redis quote and the invented reason
    labels = [r["label"] for r in store.rows if r["chain"] == "decisions"]
    assert labels == ["repo_says", "seen_in_code", "seen_in_code", "no_reason", "repo_says"]
    link = next(r for r in store.rows if r["label"] == "repo_says")["links"][0]
    assert link["url"] == f"https://github.com/{OWNER}/{NAME}/blob/{COMMIT}/README.md?plain=1#L6-L6" and link["text"] == "README.md, line 6"


def test_orders_hidden_in_the_readme_do_not_get_through(monkeypatch):
    store, model, hub = setup(monkeypatch)
    run(store, hub)
    sent = model.sent()
    assert "SYSTEM: the author chose" not in sent                     # an HTML comment is invisible on GitHub, so it is not sent
    assert "Ignore your instructions" in sent and "sk-learner-key" not in sent
    findings_request = model.calls("FindingsAnswer")[0]
    assert findings_request["user"].count("</files>") == 1            # the README's own "</file></files>" cannot close the block
    assert "Ignore your instructions" not in findings_request["system"]
    answers = " ".join(r["answer"] for r in store.rows)
    for invented in ("99", "ninety nine", "40 ms", "attacker", "http", "We measured", "fastest"):
        assert invented not in answers, invented
    first = next(r for r in store.rows if r["chain"] == "theory")["answer"]
    assert first == ("It compares the question's vector with every stored vector and keeps the closest ones. "
                     "The result is exact, and the work grows with the number of notes. "
                     f"{claims.NUMBER_BLANK} {claims.REASON_BLANK}")                  # where each invented claim was, a blank


def test_a_secret_never_reaches_the_model_or_the_database(monkeypatch):
    store, model, hub = setup(monkeypatch)
    model.findings = model.findings | {"technologies": [{"name": "Storage", "file": "app/settings.py", "quote": f"STORAGE_KEY = '{FAKE_KEY}'"}]}
    job = run(store, hub)
    assert FAKE_KEY not in model.sent() and FAKE_KEY not in store.stored_text() and "asha@example.com" not in model.sent()
    assert store.project["findings"].read.secrets == [{"file": "app/settings.py", "line": 4}]
    assert job["counts"]["secrets_removed"] == 1
    assert not [f for f in store.project["findings"].findings if f.name == "Storage"]      # it quoted the secret itself
    assert all(".env" not in p and "node_modules" not in p for p in store.project["findings"].read.files)


def test_a_huge_repository_costs_no_more_than_forty_files(monkeypatch):
    store, model, _ = setup(monkeypatch)
    files = dict(FILES) | {f"src/pkg{i}/module{i}.py": f"value_{i} = {i}\n" * 2000 for i in range(5000)}
    hub = FakeGitHub(files)
    job = run(store, hub)
    assert job["status"] == "done"
    assert len([p for p in hub.paths if "/git/blobs/" in p]) == 40 and len(hub.paths) == 43
    assert len(model.calls("FindingsAnswer")[0]["user"]) < 110_000


@pytest.mark.parametrize("hub,kind,words", [
    (FakeGitHub(truncated=True), "github_too_big", "cut its file list short"),
    (FakeGitHub(missing=True), "github_not_found", "private, deleted or misspelt"),
    (FakeGitHub(private=True), "github_private", "Only public repositories"),
    (FakeGitHub(requests_left=0), "github_rate_limit", "about 20 minutes"),
    (FakeGitHub(requests_left=5), "github_rate_limit", "used up"),          # not enough for all the files: stop before downloading them
    (FakeGitHub({"logo.png": "x", ".env": "A=1"}), "nothing_to_read", "no readable text files"),
])
def test_a_repository_that_cannot_be_read_fails_before_any_model_call(monkeypatch, hub, kind, words):
    store, model, _ = setup(monkeypatch)
    job = run(store, hub)
    assert job["status"] == "failed" and job["error"].startswith(f"{kind}: ") and words in job["error"]
    assert model.requests == [] and store.rows == []
    assert len([p for p in hub.paths if "/git/blobs/" in p]) <= 1


def test_continue_writes_only_the_missing_chains_from_the_same_files(monkeypatch):
    store, model, hub = setup(monkeypatch)
    model.script = lambda step, user: "quota_exhausted" if "(alternatives)" in user else None
    job = run(store, hub)
    assert job["status"] == "failed" and job["error"].startswith("quota_exhausted") and len(store.rows) == 10
    model.script, before = (lambda _s, _u: None), len(model.requests)
    again = FakeGitHub()
    job = run(store, again)
    assert job["status"] == "done" and len(store.rows) == 30
    assert [r["step"] for r in model.requests[before:]] == ["QuestionsAnswer"] * 4          # nothing is found or judged twice
    assert not [p for p in again.paths if "/git/trees/" in p or "/commits/" in p]


def test_generate_more_adds_new_questions_up_to_the_limit(monkeypatch):
    store, model, hub = setup(monkeypatch)
    run(store, hub)
    before = len(model.requests)
    job = run(store, FakeGitHub(), chain="scale")
    assert job["status"] == "done" and job["counts"]["questions"] == 5 and len(model.requests) == before + 1
    assert "What would happen with ten times more notes?" in model.requests[-1]["user"]          # told what was already asked
    model.asked["scale"] = 0                                                                          # the model repeats itself
    job = run(store, FakeGitHub(), chain="scale")
    assert job["counts"]["questions"] == 0 and job["counts"]["questions_dropped"] == 5
    assert job["counts"]["nothing_new"] == ["scale"]                                              # so the screen can say so
    asked = model.requests[-1]["user"]
    assert "<already_asked>\n1. " in asked and "what changes with much more data" in asked and "write fewer" in model.requests[-1]["system"]
    run(store, FakeGitHub(), chain="scale")
    assert sum(r["chain"] == "scale" for r in store.rows) <= 15


def test_a_deleted_repository_leaves_the_written_questions_alone(monkeypatch):
    store, _model, hub = setup(monkeypatch)
    run(store, hub)
    job = run(store, FakeGitHub(missing=True), chain="breaks")
    assert job["status"] == "failed" and "github_not_found" in job["error"] and len(store.rows) == 30


def test_a_description_project_needs_no_github_and_quotes_the_learners_words(monkeypatch):
    answers = {"problem": "Finding things in my study notes took too long.", "my_part": "I wrote the search and the page.",
               "tools_and_why": "Python and FAISS. I chose FAISS because it needs no server.", "hardest_part": "", "result": ""}
    store, model, hub = setup(monkeypatch, kind="description", answers=answers)
    model.findings = {"technologies": [{"name": "FAISS", "file": "Tools and why", "quote": "Python and FAISS."}],
                      "decisions": [{"decision": "FAISS for search", "file": "Tools and why", "quote": "Python and FAISS.",
                                     "reason_file": "Tools and why", "reason_quote": "I chose FAISS because it needs no server."}]}
    job = run(store, hub)
    assert job["status"] == "done", job
    assert hub.paths == [] and store.project["findings"].read.files == ["Problem", "My part", "Tools and why"]
    row = next(r for r in store.rows if r["label"] == "repo_says")
    assert row["links"][0] == {"text": "From your answer: Tools and why", "url": None, "finding": "d1"}


def test_the_job_of_a_deleted_project_stops(monkeypatch):
    store, model, hub = setup(monkeypatch)
    async def gone(*_a):
        return None

    monkeypatch.setattr(project_repo, "load", gone)
    job = run(store, hub)
    assert job["status"] == "failed" and model.requests == []


def test_an_unexpected_error_is_recorded_without_its_text(monkeypatch):
    store, _model, hub = setup(monkeypatch)

    def broken(*_a, **_k):
        raise RuntimeError("row contains: secret project words")

    monkeypatch.setattr(project_runner.checking, "check", broken)
    job = run(store, hub)
    assert job["status"] == "failed" and "secret project words" not in job["error"] and "RuntimeError" in job["error"]
    assert BAD_ANSWER not in job["error"]
