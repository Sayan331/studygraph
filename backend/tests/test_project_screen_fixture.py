"""
test_project_screen_fixture.py - the file the browser tests show is exactly what the server answers for the made-up repository.

Why this file exists:
- The browser tests mock the whole API. If they invented their own answers, the screens could drift from the server. Here the real job and the
  real route run with the fake model and the made-up repository, and the result must equal frontend/tests/fixtures/project-view.json.
- To write the file again after a change: set WRITE_FIXTURES=1 and run this test.
"""
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from app.api import projects
from app.db import project_repo, repo
from app.ingestion.embedder import FakeEmbedder
from app.pipeline import project_runner
from app.schemas.jobs import JobStatus, LatestJob
from tests.fakes_projects import FakeGitHub, FakeModel, FakeStore

FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "project-view.json"


def fixed(n: int) -> str:
    return str(UUID(int=0xA0000000_0000_4000_8000_000000000000 + n))


def test_the_browser_tests_show_what_the_server_answers(monkeypatch):
    store, model = FakeStore(note="I wrote the search in app/. Mail me: asha@example.com"), FakeModel()
    store.project["my_part"] = "I wrote the search in app/."
    store.install(monkeypatch, model)
    job_id = uuid4()

    async def latest(*_a):
        return LatestJob(id=job_id, kind="project_questions", status="done", stage="done", updated_at=datetime.now(timezone.utc))

    async def get_job(*_a):
        now = datetime.now(timezone.utc)
        return JobStatus(id=job_id, roadmap_id=store.roadmap_id, kind="project_questions", status="done", stage="done", counts={},
                         created_at=now, updated_at=now)

    monkeypatch.setattr(project_repo, "latest_job", latest)
    monkeypatch.setattr(repo, "get_job", get_job)

    async def scenario():
        await project_runner.run_project_job(job_id=job_id, roadmap_id=store.roadmap_id, project_id=store.id, user_id=store.user_id,
                                             provider="gemini", api_key="k", session_factory=store.factory, client=FakeGitHub().client(),
                                             embedder=FakeEmbedder())
        return await projects.get_project(store.id, user_id=store.user_id, session=None)

    view = asyncio.run(scenario()).model_dump(mode="json")
    view["id"], view["job"]["id"] = fixed(1), fixed(2)
    for n, question in enumerate((q for chain in view["chains"] for q in chain["questions"]), start=100):
        question["id"] = fixed(n)
    if os.environ.get("WRITE_FIXTURES"):
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(view, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == view
