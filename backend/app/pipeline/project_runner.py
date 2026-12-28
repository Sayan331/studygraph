"""
project_runner.py - the background job of kind `project_questions`: read a project, check what was found, write the question chains.

Why this file exists:
- Reading a repository and writing six chains takes a few minutes on a free key, so the route answers at once and this runs behind it. It never
  raises: every outcome ends in the job row.
- Each step is saved as soon as it is done (the findings, then each chain), so "Continue" after a failure asks only for what is missing.
- Everything read is cleaned first: secrets and contact details are taken out before any text reaches a model or the database.
- No file is kept. To write more questions the same files are read again, at the same commit.
- Only ids and error kinds are logged: a log must not hold what is in somebody's project.
"""
import asyncio
import json
import logging
from uuid import UUID

from app.agents import projects as agent
from app.algorithms import chains, claims, findings as checking, project_links, redact, repo_files
from app.db import project_repo, repo
from app.ingestion import github
from app.llm import gateway
from app.llm.gateway import CallRecord, LLMError
from app.limits import ProjectLimits, get_limits
from app.pipeline.resolve_runner import get_embedder
from app.pipeline.runner import SessionFactory, _default_factory, tally
from app.schemas.projects import ProjectFindings, ReadSummary

log = logging.getLogger("studygraph.projects")

DEADLINE_SECONDS = 900
AT_ONCE = 5                      # files downloaded at the same time
ANSWER_TITLES = {"problem": "Problem", "my_part": "My part", "tools_and_why": "Tools and why", "hardest_part": "Hardest part", "result": "Result"}


class ProjectError(Exception):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def _notebook(text: str) -> str:
    """The code and words of a notebook, without its saved outputs."""
    try:
        cells = json.loads(text)["cells"]
        return "\n\n".join("".join(c.get("source") or []) for c in cells)
    except (ValueError, KeyError, TypeError):
        return ""


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit("\n", 1)[0]


def clean_files(raw: dict[str, str], limits: ProjectLimits) -> tuple[dict[str, str], list[dict]]:
    """(what may be sent on, in the order given and within the size budget; where secrets were removed)."""
    sources: dict[str, str] = {}
    secrets: list[dict] = []
    total = 0
    for path, text in raw.items():
        if path.lower().endswith(".ipynb"):
            text = _notebook(text)
        text = redact.strip_hidden(text.replace("\r\n", "\n"), markdown=path.lower().endswith((".md", ".rst")))
        cleaned, hits = redact.redact_secrets(text)
        cleaned = redact.redact_contacts(cleaned, own_words=False)
        secrets += [{"file": path, "line": line} for line in hits]
        room = limits.total_chars - total
        piece = _cut(cleaned, min(room, limits.doc_chars if path.lower().endswith((".md", ".rst")) else limits.file_chars))
        if piece.strip():
            sources[path] = piece
            total += len(piece)
    return sources, secrets


async def _download(client: github.GitHubClient, owner: str, name: str, wanted: dict[str, str]) -> dict[str, str]:
    """path -> text for path -> blob id. The first file is fetched alone: its answer says how many requests are left."""
    if not wanted:
        return {}
    paths = list(wanted)
    first = await client.blob(owner, name, wanted[paths[0]])
    client.check_room(len(paths) - 1)
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(path: str) -> str | None:
        async with gate:
            return await client.blob(owner, name, wanted[path])

    rest = await asyncio.gather(*(one(p) for p in paths[1:]))
    return {p: text for p, text in zip(paths, [first, *rest]) if text is not None}


async def read_repository(client: github.GitHubClient, project: dict, limits: ProjectLimits) -> tuple[dict[str, str], ReadSummary, str]:
    """(cleaned files, what was read, the commit). The first time the files are chosen; later the same ones are read again."""
    owner, name = github.parse_repo(project["repo_url"])
    known: ReadSummary = project["findings"].read
    commit = project["commit_sha"]
    if commit and known.blobs:
        wanted, tested = dict(known.blobs), known.has_tests
    else:
        commit = await client.head(owner, name)
        tree = await client.tree(owner, name, commit)
        picked = repo_files.pick(tree, project["my_part"], max_files=limits.max_files, max_bytes=limits.max_file_bytes)
        if not picked:
            raise ProjectError("nothing_to_read", "We found no readable text files in this repository.")
        client.check_room(len(picked))
        wanted, tested = {f.path: f.sha for f in picked}, repo_files.has_tests([f.path for f in tree])
    sources, secrets = clean_files(await _download(client, owner, name, wanted), limits)
    if not sources:
        raise ProjectError("nothing_to_read", "We found no readable text files in this repository.")
    summary = ReadSummary(files=list(sources), blobs={p: wanted[p] for p in sources}, secrets=secrets, has_tests=tested,
                          dropped_quotes=known.dropped_quotes)
    return sources, summary, commit


def read_description(answers: dict[str, str]) -> tuple[dict[str, str], ReadSummary]:
    sources = {title: answers[key] for key, title in ANSWER_TITLES.items() if answers.get(key, "").strip()}
    return sources, ReadSummary(files=list(sources))


def _rows(drafts: list, project: dict, commit: str | None) -> list[dict]:
    rows = []
    for d in drafts:
        links = []
        if d.finding:
            shown = ([d.finding.reason] if d.label == "repo_says" else []) + [d.finding]
            links = [project_links.link(project["kind"], project["repo_url"], commit, p).model_dump() | {"finding": d.finding.id} for p in shown]
        rows.append({"question": d.question, "answer": d.answer, "checks": d.interviewer_checks, "mistake": d.common_mistake,
                     "label": d.label, "links": links})
    return rows


async def run_project_job(
    *, job_id: UUID, roadmap_id: UUID, project_id: UUID, user_id: str, provider: str, api_key: str, chain: str | None = None,
    session_factory: SessionFactory | None = None, client: github.GitHubClient | None = None, embedder=None,
    deadline_seconds: float = DEADLINE_SECONDS,
) -> None:
    """Read (if needed), find (once), then write the missing chains, or five more questions for `chain`. Never raises."""
    factory = session_factory or _default_factory()
    limits = get_limits().projects
    records: list[CallRecord] = []
    recorder_token = gateway.call_recorder.set(records)
    label_token = gateway.call_label.set(str(job_id)[:8])
    client = client or github.GitHubClient()
    counts: dict[str, object] = {}

    async def write(fn, *args, **kwargs) -> None:
        async with factory() as session, session.begin():
            await fn(session, *args, **kwargs)

    async def fail(kind: str, message: str) -> None:
        log.warning("project job %s failed (%s)", job_id, kind)
        try:
            await write(repo.update_job, job_id, status="needs_key" if kind == "auth" else "failed",
                        error=repo.format_error(kind, message.replace(api_key, "[key]")), counts=counts | tally(records, provider))
        except Exception as exc:
            log.error("project job %s: could not record the failure (%s)", job_id, type(exc).__name__)

    async def work() -> None:
        async with factory() as session:
            project = await project_repo.load(session, project_id, user_id)
            written = await project_repo.questions(session, project_id) if project else []
        if project is None:
            raise ProjectError("not_found", "This project was deleted.")
        model = agent.Model(provider=provider, api_key=api_key)
        note = project["my_part"]

        await write(repo.update_job, job_id, stage="reading")
        if project["kind"] == "repo":
            sources, summary, commit = await read_repository(client, project, limits)
        else:
            (sources, summary), commit = read_description(project["answers"]), None
        counts.update(files_read=len(sources), secrets_removed=len(summary.secrets), github_requests=client.requests)
        known = claims.known_from([*sources.values(), note], summary.has_tests)

        found = project["findings"].findings
        if not found:
            await write(repo.update_job, job_id, stage="finding", counts=counts)
            found, summary.dropped_quotes = checking.check(await agent.find(model, sources, note), sources, known, limits)
            if not found:
                raise ProjectError("nothing_found", "We could not point at anything in the text we read. Check that this is the right project, or add more to your description.")
            says_why = await agent.check_reasons(model, found)
            for f in found:
                if f.id not in says_why:
                    f.reason = None
            summary.numbers, summary.phrases = sorted(known.numbers), sorted(known.phrases)
            await write(project_repo.save_findings, project_id, ProjectFindings(findings=found, read=summary), commit)
        counts.update(findings=len(found), quotes_dropped=summary.dropped_quotes)

        done = {q["chain"] for q in written}
        todo = [chain] if chain else [c for c in chains.CHAIN_IDS if c not in done]
        asked = [q["question"] for q in written]
        vectors = embedder or get_embedder()
        counts.update(questions=0, questions_dropped=0)
        await write(repo.update_job, job_id, stage="writing", counts=counts)
        for name in todo:
            room = limits.max_questions_per_chain - sum(q["chain"] == name for q in written)
            wanted = min(limits.questions_per_chain, room)
            if wanted <= 0:
                continue
            answers = await agent.write_chain(model, name, found, sources=sources, note=note, already_asked=asked, count=wanted)
            kept, dropped = await chains.drafts(name, answers, found, known, asked, most=wanted, embed=vectors.embed,
                                                similar=limits.similar_question)
            await write(project_repo.add_questions, roadmap_id, project_id, name, _rows(kept, project, commit))
            asked += [d.question for d in kept]
            if not kept:          # every question repeated one already asked, or none was left to ask: the screen says so
                counts["nothing_new"] = [*counts.get("nothing_new", []), name]
            counts.update(questions=counts["questions"] + len(kept), questions_dropped=counts["questions_dropped"] + dropped)
            await write(repo.update_job, job_id, stage="writing", counts=counts)

    try:
        await write(repo.update_job, job_id, status="running", stage="starting")
        try:
            async with asyncio.timeout(deadline_seconds):
                await work()
            await write(repo.update_job, job_id, status="done", stage="done", counts=counts | tally(records, provider), error=None)
        except github.GitHubError as err:
            await fail(f"github_{err.kind}", str(err))
        except ProjectError as err:
            await fail(err.kind, str(err))
        except LLMError as err:
            await fail(err.kind, str(err))
        except TimeoutError:
            await fail("deadline", "This took too long. What was finished is kept: press Continue.")
    except Exception as exc:          # only the type: a database error message can hold the project's text
        await fail("internal", f"Something went wrong ({type(exc).__name__}). What was finished is kept.")
    finally:
        await client.close()
        gateway.call_recorder.reset(recorder_token)
        gateway.call_label.reset(label_token)
