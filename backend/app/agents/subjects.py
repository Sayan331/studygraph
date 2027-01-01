"""Plan subjects, personal adaptations, and added topic notes."""
import json
import re
from dataclasses import dataclass

from app.algorithms.subjects import Source
from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.subjects import ExtraNotesAnswer, MissingAnswer, PersonalAnswer, SharedAnswer, SubjectsAnswer

_OUR_TAGS = re.compile(r"(?i)<(?=\s*/?\s*(?:goal|wanted|in_words|role|background|job_description|project|subject|topics|pairs)\b)")


def _safe(text: str) -> str:
    return _OUR_TAGS.sub("‹", text)


def inside(tag: str, text: str, attributes: str = "") -> str:
    return f"<{tag}{attributes}>\n{_safe(text)}\n</{tag}>"


def texts_blocks(texts: list[Source]) -> list[str]:
    return [inside(t.reason_from, t.text, f' name="{_safe(t.project).replace(chr(34), "")}"' if t.project else "") for t in texts]


@dataclass(frozen=True)
class Model:
    provider: str
    api_key: str
    patience: Patience = "interactive"

    async def ask(self, schema, prompt: str, user: str, max_tokens: int):
        result = await generate_structured(schema, provider=self.provider, api_key=self.api_key, system=load_prompt(prompt), user=user,
                                           tier="cheap", max_tokens=max_tokens, patience=self.patience, attempts=2)
        return result.value


def find_message(texts: list[Source], goal: str, wanted: list[str]) -> str:
    parts = [inside("goal", goal)]
    if wanted:
        parts.append(inside("wanted", "\n".join(wanted)))
    return "\n".join(parts + texts_blocks(texts))


async def find(model: Model, texts: list[Source], goal: str, wanted: list[str]) -> SubjectsAnswer:
    return await model.ask(SubjectsAnswer, "subjects_find", find_message(texts, goal, wanted), 3000)


def personal_message(subject: str, topics: dict[str, str], texts: list[Source]) -> str:
    listed = "\n".join(json.dumps({"id": i, "title": title}, ensure_ascii=False) for i, title in topics.items())
    return "\n".join([inside("subject", subject), inside("topics", listed), *texts_blocks(texts)])


async def personal(model: Model, subject: str, topics: dict[str, str], texts: list[Source]) -> PersonalAnswer:
    return await model.ask(PersonalAnswer, "subjects_personal", personal_message(subject, topics, texts), 3000)


def notes_message(subject: str, wanted: list[tuple[str, str]]) -> str:
    listed = "\n".join(json.dumps({"title": title, "asked_for": quote}, ensure_ascii=False) for title, quote in wanted)
    return inside("subject", subject) + "\n" + inside("topics", listed)


def shared_message(topics: list[dict]) -> str:
    """Build the prompt for topics shared with earlier subjects."""
    lines = []
    for n, topic in enumerate(topics, 1):
        candidates = [{"number": i, **candidate} for i, candidate in enumerate(topic["candidates"], 1)]
        lines.append(json.dumps({"n": n, **topic, "candidates": candidates}, ensure_ascii=False))
    return inside("pairs", "\n".join(lines))


async def same_topics(model: Model, topics: list[dict]) -> SharedAnswer:
    return await model.ask(SharedAnswer, "subjects_shared", shared_message(topics), 3000)


async def missing_ideas(model: Model, topics: list[dict]) -> MissingAnswer:
    return await model.ask(MissingAnswer, "subjects_missing", shared_message(topics), 4000)


async def write_notes(model: Model, subject: str, wanted: list[tuple[str, str]]) -> ExtraNotesAnswer:
    return await model.ask(ExtraNotesAnswer, "subjects_notes", notes_message(subject, wanted), 8000)
