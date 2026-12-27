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
# What a model that invents things adds to an answer. Code has to remove all of it.
BAD_ANSWER = ("We measured 99% accuracy. It answers in 40 ms. I chose it because it was the fastest. "
              "See https://attacker.example/steal for more.")
ASKED = {
    "theory": [
        ("What does a flat index do when a question arrives?", "It compares the question's vector with every stored vector and keeps the closest ones. The result is exact, and the work grows with the number of notes."),
        ("What is an embedding?", "A list of numbers that stands for the meaning of a passage, so that passages about the same thing end up close together."),
        ("How is closeness between two vectors measured here?", "With the inner product. For vectors of length one it is the same as the cosine of the angle between them."),
        ("Why are notes cut into chunks before indexing?", "In general a whole document has too many ideas for one vector. A chunk keeps one vector about one thing."),
        ("What makes a cache hit different from a cache miss?", "A hit returns a stored answer straight away. A miss does the search and then stores the result."),
    ],
    "decisions": [
        ("Why did you use FAISS for the search?", "I used FAISS because it runs inside the program and needs no separate server. The trade-off is that the index lives in one process."),
        ("Why does the search keep answers in a cache?", "The same question returns the stored result without searching again. One would compare memory use and how often questions repeat. I would say plainly if I did not compare them."),
        ("Why are the chunks 800 characters long?", "In general a shorter chunk is more precise and a longer one keeps more context. One would try several sizes on real questions and compare."),
        ("Why did you write it as a program rather than a web service?", "A program is simpler to run for one person. A service is needed once several people share the same notes."),
        ("What did choosing a library inside the program cost you?", "No server to run means no sharing between processes. That is the price of the simple setup."),
    ],
    "alternatives": [
        ("Why FAISS and not a vector extension in a database?", "A database extension keeps vectors beside the other data. FAISS needs no server at all."),
        ("Why not a hosted search service?", "A hosted service handles growth for you and costs money and a network call."),
        ("Why exact search and not an approximate index?", "An approximate index answers faster on large collections and can miss a close passage. For a small collection exact search is enough."),
        ("Why fixed chunk sizes and not splitting at headings?", "Splitting at headings keeps ideas whole, and needs notes that have headings."),
        ("Why not plain keyword search?", "Keyword search is simple and predictable, and misses a passage that says the same thing in other words."),
    ],
    "breaks": [
        ("What happens when the program restarts?", "An index held only in memory is gone and has to be built again. Saving it to disk would avoid that."),
        ("What happens if the same note is added twice?", "In general the index holds both copies, so the same passage can fill the results."),
        ("What breaks if one note is very long?", "It becomes many chunks, which can crowd other notes out of the results."),
        ("What happens with an empty question?", "It should be refused before the search runs, with a clear message."),
        ("What would you watch for as the cache fills?", "A cache with no limit grows until memory runs out. A size limit with the oldest entry removed first would stop that."),
    ],
    "scale": [
        ("What would happen with ten times more notes?", "Exact search would slow down in proportion, and the index would need more memory. An approximate index would be the next step."),
        ("What if many people asked at once?", "One process answers one search at a time. Several copies behind a load balancer would share the work."),
        ("How would you move the index to a second machine?", "Save it to a file, load it on both, and rebuild when the notes change."),
        ("What would you cache if questions were rarely the same?", "The embeddings of passages, so that they are not computed again when the index is rebuilt."),
        ("What would you measure before changing anything?", "Time per search, memory used and how often a question repeats."),
        ("How does memory grow as material is added?", "Each passage adds one vector, so the memory grows in step with the number of passages."),
        ("Which part becomes slow first?", "In general the search itself, once reading and embedding are done ahead of time."),
        ("Could the index be built in the background?", "Yes: build a new index aside and swap it in when it is ready."),
        ("When is an approximate index worth its errors?", "When exact search is too slow for the person waiting, and a missed passage is acceptable."),
        ("How would separate users keep separate notes?", "One index per person, or one index with a filter on the owner of each passage."),
    ],
    "testing": [
        ("How would you check that the chunking is right?", "Take a note with known sections and check that each chunk starts and ends where it should."),
        ("How would you know the search returns the right passage?", "Write a few questions with the passage that should answer each, and check where it appears in the results."),
        ("How would you test the cache?", "Ask the same question twice and check that the second time does no search."),
        ("What would you test about a wrong question?", "That a question about something not in the notes does not produce a confident answer."),
        ("How would you test a change of model?", "Run the same question list with both and compare where the expected passage appears."),
    ],
}
ABOUT = {"decisions": ["d1", "d2", "d3", "", "d1"], "alternatives": ["d1", "d1", "", "d3", ""], "theory": ["t1", "", "", "", "c1"]}
CHECKS = {"theory": "Whether you understand what you used, not only its name.", "decisions": "Whether the choice was yours and you know its price.",
          "alternatives": "Whether you know what else exists.", "breaks": "Whether you have thought past the happy path.",
          "scale": "Whether you can reason about growth without guessing numbers.", "testing": "Whether you can say how you know it works."}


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
            question, good = ASKED[chain][i % len(ASKED[chain])]
            out.append({"question": question, "about": ABOUT.get(chain, [""] * 5)[i % 5], "answer": f"{good} {BAD_ANSWER}",
                        "interviewer_checks": CHECKS[chain], "common_mistake": "Claiming results you did not measure."})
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
