"""
segment_judge.py - the LLM judges how well each retrieved transcript chunk teaches one concept.

Why this file exists:
- Vector search finds chunks that SOUND related; only a judgement says whether a chunk really teaches the concept. One cheap LLM call per concept judges all its ~12 retrieved chunks at once.
- Verdicts are cached per (concept_key, chunk_id) in `segment_judgements`, shared across roadmaps: the same concept
  on the same chunk is never judged twice. `plan_judging` splits chunks into cached and to-judge.
- Code, not the model, checks the answer: every verdict must reference a chunk we sent, chunks the model skipped
  count as coverage 0 (no second request), and a summary that copies the transcript is blanked (users see the
  judge's own sentence, never transcript text).
- Only cheap-tier models are used (a user may be waiting; this runs in a background job).
"""
import re
from dataclasses import dataclass

from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.graph import Concept
from app.schemas.mapping import ChunkVerdict, VerdictBatch

COPY_RUN_WORDS = 8          # a summary sharing 8 words in a row with its chunk is treated as copied
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WORDS = re.compile(r"[a-z0-9']+")


def title_key(title: str) -> str:
    """A concept name as verdicts are filed under it: lowercase, without punctuation."""
    return _NON_ALNUM.sub(" ", title.lower()).strip()


def concept_key(concept: Concept) -> str:
    """Normalised concept identity, shared across roadmaps."""
    return title_key(concept.title)


def copies_transcript(summary: str, chunk_text: str, run: int = COPY_RUN_WORDS) -> bool:
    """True if `summary` contains `run` or more consecutive words that also appear consecutively in the chunk."""
    s, c = _WORDS.findall(summary.lower()), _WORDS.findall(chunk_text.lower())
    if len(s) < run or len(c) < run:
        return False
    grams = {tuple(c[i:i + run]) for i in range(len(c) - run + 1)}
    return any(tuple(s[i:i + run]) in grams for i in range(len(s) - run + 1))


@dataclass
class JudgeChunk:
    chunk_id: int
    start_s: float
    end_s: float
    text: str


def build_user_message(concept: Concept, chunks: list[JudgeChunk]) -> str:
    terms = ", ".join(concept.key_terms) or "none"
    body = "\n".join(f"<c{i}>{c.text}</c{i}>" for i, c in enumerate(chunks, start=1))
    return (f"<concept>\nTitle: {concept.title}\nDescription: {concept.description}\nKey terms: {terms}\n"
            f"Learner level: {concept.level}\n</concept>\n<chunks>\n{body}\n</chunks>")


def reconcile(chunks: list[JudgeChunk], batch: VerdictBatch) -> dict[int, ChunkVerdict]:
    """Map verdicts back to chunk ids. Unknown refs are ignored; duplicates keep the first; missing = coverage 0."""
    by_ref = {f"c{i}": c for i, c in enumerate(chunks, start=1)}
    out: dict[int, ChunkVerdict] = {}
    for verdict in batch.verdicts:
        chunk = by_ref.get(verdict.ref.strip().lower())
        if chunk is None or chunk.chunk_id in out:
            continue
        if copies_transcript(verdict.summary, chunk.text):
            verdict = verdict.model_copy(update={"summary": ""})
        out[chunk.chunk_id] = verdict
    for chunk in chunks:
        out.setdefault(chunk.chunk_id, ChunkVerdict(ref="", coverage=0, depth="intro", clarity=1, summary=""))
    return out


async def judge_chunks(concept: Concept, chunks: list[JudgeChunk], *, provider: str, api_key: str) -> tuple[dict[int, ChunkVerdict], str]:
    """One cheap call for all `chunks`. Returns ({chunk_id: verdict}, model name used)."""
    if not chunks:
        return {}, ""
    result = await generate_structured(
        VerdictBatch, provider=provider, api_key=api_key, system=load_prompt("segment_judge"),
        user=build_user_message(concept, chunks), tier="cheap", max_tokens=4096, patience="background")
    return reconcile(chunks, result.value), result.calls[-1].model
