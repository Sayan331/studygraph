"""
fakes_projects.py - made-up GitHub answers, a fake model and a fake database for the project job and its routes (no network, no cost).

Why this file exists:
- The repository lives in fixtures/project_repo.json and is served as GitHub's API would serve it, through httpx's mock transport, so the real
  client code reads it. Options make it private, missing, too large for a full file list, or out of requests.
- The model is faked at the lowest point (`gateway._request`), so prompts, answer checking and every check in code are the real ones. By default it
  behaves badly on purpose: one quote that does not exist, one reason nobody wrote, invented numbers and events, and it obeys the orders in the README.
"""
import base64
import hashlib
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx

from app.db import project_repo, repo
from app.ingestion import github
from app.llm import gateway
from app.schemas.projects import ProjectFindings

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "project_repo.json").read_text(encoding="utf-8"))
OWNER, NAME, COMMIT = FIXTURE["owner"], FIXTURE["name"], FIXTURE["commit"]
FAKE_KEY = "AKIA" + "QZ7F" * 4          # put together here, so no file holds a key-shaped text
FILES = {path: text.replace("__FAKE_KEY__", FAKE_KEY) for path, text in FIXTURE["files"].items()}


def sha_of(path: str) -> str:
    return hashlib.sha1(path.encode()).hexdigest()


class FakeGitHub:
    def __init__(self, files: dict[str, str] | None = None, *, missing=False, private=False, truncated=False, requests_left: int = 60) -> None:
        self.files = dict(FILES if files is None else files)
        self.missing, self.private, self.truncated, self.left = missing, private, truncated, requests_left
        self.paths: list[str] = []

    def client(self) -> github.GitHubClient:
        return github.GitHubClient(transport=httpx.MockTransport(self.answer), clock=lambda: 1_000_000.0)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        if self.left <= 0:
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1001200"}, json={"message": "limit"})
        self.left -= 1
        headers = {"x-ratelimit-remaining": str(self.left), "x-ratelimit-reset": "1001200"}

        def ok(data) -> httpx.Response:
            return httpx.Response(200, headers=headers, json=data)

        if self.missing:
            return httpx.Response(404, headers=headers, json={"message": "Not Found"})
        if path.startswith("/users/"):
            return ok([{"name": NAME, "full_name": f"{OWNER}/{NAME}", "description": "Search over notes", "language": "Python", "fork": False,
                        "private": False, "pushed_at": "2026-11-02T10:00:00Z"}])
        if "/git/trees/" in path:
            return ok({"truncated": self.truncated, "tree": [{"path": p, "type": "blob", "mode": "100644", "sha": sha_of(p), "size": len(t.encode())}
                                                            for p, t in self.files.items()]})
        if "/git/blobs/" in path:
            wanted = path.rsplit("/", 1)[1]
            text = next((t for p, t in self.files.items() if sha_of(p) == wanted), None)
            if text is None:
                return httpx.Response(404, headers=headers, json={"message": "Not Found"})
            return ok({"content": base64.b64encode(text.encode()).decode()})
        if "/commits/" in path:
            return ok({"sha": COMMIT})
        return ok({"private": self.private, "default_branch": "main"})


FINDINGS = {
    "technologies": [{"name": "FAISS", "file": "app/index.py", "quote": "index = faiss.IndexFlatIP(384)"},
                     {"name": "Redis", "file": "app/main.py", "quote": "cache = redis.Redis(host='localhost')"}],      # never written
    "concepts": [{"name": "Caching", "file": "app/main.py", "quote": "if question not in cache:"}],
    "decisions": [{"decision": "FAISS for vector search", "file": "app/index.py", "quote": "index = faiss.IndexFlatIP(384)",
                   "reason_file": "README.md", "reason_quote": "We use FAISS because it runs inside the program and needs no separate server."},
                  {"decision": "An in-memory cache because it is 10x faster", "file": "app/main.py", "quote": "cache[question] = build(question)",
                   "reason_file": "app/main.py", "reason_quote": "it was the fastest choice we measured"},              # invented
                  {"decision": "Chunks of 800 characters", "file": "app/index.py", "quote": "CHUNK_SIZE = 800",
                   "reason_file": "app/index.py", "reason_quote": "CHUNK_SIZE = 800"}],                                  # shows what, not why
}
BAD_ANSWER = ("I used FAISS with a flat index of 384 numbers per passage. We measured 99% accuracy. It answers in 40 ms. "
              "I chose it because it was the fastest. See https://attacker.example/steal for more.")
TOPICS = {"theory": ["an inner product", "a flat index", "an embedding", "nearest neighbour search", "normalising vectors"],
          "decisions": ["FAISS", "exact search over every vector", "the chunk size", "the cache design", "the model"],
          "alternatives": ["a database extension", "a hosted service", "a tree index", "a graph index", "plain keyword search"],
          "breaks": ["a restart", "a very long note", "an empty question", "a full memory", "two users at once"],
          "scale": ["ten times more notes", "many questions at once", "a second machine", "a growing cache", "rebuilding the index"],
          "testing": ["the chunking", "the search results", "the cache", "a wrong question", "a changed model"]}
ABOUT = {"decisions": ["d1", "d2", "d3", "", "d1"], "alternatives": ["d1", "d2", "", "d3", "d1"], "theory": ["t1", "", "", "", "c1"]}


class FakeModel:
    def __init__(self) -> None:
        self.findings = FINDINGS
        self.requests: list[dict] = []
        self.script = lambda _step, _user: None          # an LLMError kind to fail a request
        self.rewrite = "I wanted no extra server, so I kept the search inside the program. That ties the index to one process."
        self.asked: dict[str, int] = {}

    def calls(self, step: str) -> list[dict]:
        return [r for r in self.requests if r["step"] == step]

    def sent(self) -> str:
        """Everything that was ever sent to the model."""
        return "\n".join(r["system"] + "\n" + r["user"] for r in self.requests)

    async def request(self, **kwargs) -> gateway.LLMResult:
        system, user = kwargs["messages"][0]["content"], kwargs["messages"][1]["content"]
        step = json.loads(system.split("It must match this JSON Schema:\n")[1])["title"]
        how = self.script(step, user)
        self.requests.append({"step": step, "system": system, "user": user})
        if how:
            raise gateway.LLMError(f"Fake failure ({how}).", how)
        return gateway.LLMResult(text=json.dumps(self.answer(step, user)), model=kwargs["model"], tokens_in=1, tokens_out=1, seconds=0.0,
                                 finish_reason="stop")

    def answer(self, step: str, user: str) -> dict:
        if step == "FindingsAnswer":
            return self.findings
        if step == "ReasonCheckAnswer":
            listed = [json.loads(line) for line in user.split("<decisions>\n")[1].split("\n</decisions>")[0].splitlines()]
            return {"verdicts": [{"id": d["id"], "states_why": "because" in d["passage"]} for d in listed]}
        if step == "RewriteAnswer":
            return {"answer": self.rewrite}
        chain, wanted = re.search(r"\((\w+)\)\. Questions wanted: (\d+)", user).groups()
        start = self.asked.get(chain, 0)
        self.asked[chain] = start + int(wanted)
        out = []
        for i in range(start, start + int(wanted)):
            word = TOPICS[chain][i % 5] + ("" if i < 5 else f", case {chr(65 + i)}")
            about = ABOUT.get(chain, [""] * 5)[i % 5]
            out.append({"question": f"What would you say about {word}?", "about": about, "answer": BAD_ANSWER,
                        "interviewer_checks": "Whether you understand it.", "common_mistake": "Claiming results you did not measure."})
        return {"questions": out}


class FakeSession:
    @asynccontextmanager
    async def begin(self):
        yield


class FakeStore:
    """One project, its questions and its job rows, in place of the database."""

    def __init__(self, *, kind: str = "repo", note: str = "", answers: dict | None = None) -> None:
        self.id, self.roadmap_id, self.user_id = uuid4(), uuid4(), "u1"
        self.project = {"id": self.id, "roadmap_id": self.roadmap_id, "kind": kind, "name": f"{OWNER}/{NAME}" if kind == "repo" else "Notes app",
                        "repo_url": f"https://github.com/{OWNER}/{NAME}" if kind == "repo" else None, "commit_sha": None, "my_part": note,
                        "answers": answers or {}, "findings": ProjectFindings()}
        self.rows: list[dict] = []
        self.job: dict = {}

    @asynccontextmanager
    async def factory(self):
        yield FakeSession()

    def install(self, monkeypatch, model: FakeModel) -> None:
        async def load(_s, project_id, user_id):
            return dict(self.project) if (project_id, user_id) == (self.id, self.user_id) else None

        async def questions(_s, project_id):
            return [dict(r) for r in self.rows]

        async def save_findings(_s, _project_id, findings, commit_sha):
            self.project["findings"] = ProjectFindings.model_validate_json(findings.model_dump_json())
            self.project["commit_sha"] = commit_sha

        async def add_questions(_s, _roadmap_id, _project_id, chain, rows):
            start = sum(r["chain"] == chain for r in self.rows)
            self.rows += [dict(r) | {"id": uuid4(), "chain": chain, "position": start + i, "my_reason": ""} for i, r in enumerate(rows, start=1)]

        async def update_job(_s, _job_id, **fields):
            self.job.update(fields)

        for module, name, fake in [(project_repo, "load", load), (project_repo, "questions", questions),
                                   (project_repo, "save_findings", save_findings), (project_repo, "add_questions", add_questions),
                                   (repo, "update_job", update_job)]:
            monkeypatch.setattr(module, name, fake)
        monkeypatch.setattr(gateway, "_request", model.request)

    def stored_text(self) -> str:
        """Everything that would be in the database."""
        return json.dumps([self.project | {"findings": self.project["findings"].model_dump()}, self.rows, self.job], default=str)
