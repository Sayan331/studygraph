"""Find project evidence and build interview question chains."""
import json
import re
from dataclasses import dataclass

from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.projects import (Finding, FindingsAnswer, QuestionAnswer, QuestionsAnswer, ReasonCheckAnswer, RewriteAnswer)
from app.algorithms import chains

_OUR_TAGS = re.compile(r"(?i)<(?=\s*/?\s*(?:files|file|note|decisions|chain|findings|my_part|already_asked|question|found|"
                       r"old_answer|reason)\b)")


def inside(tag: str, text: str, attributes: str = "") -> str:
    """Wrap text in a tag and escape nested tag lookalikes."""
    return f"<{tag}{attributes}>\n{_OUR_TAGS.sub('‹', text)}\n</{tag}>"


@dataclass(frozen=True)
class Model:
    provider: str
    api_key: str
    patience: Patience = "background"

    async def ask(self, schema, prompt: str, user: str, max_tokens: int):
        result = await generate_structured(schema, provider=self.provider, api_key=self.api_key, system=load_prompt(prompt), user=user,
                                           tier="cheap", max_tokens=max_tokens, patience=self.patience, attempts=2)
        return result.value


def files_block(sources: dict[str, str]) -> str:
    blocks = "\n".join(inside("file", text, f' path="{path.replace(chr(34), "")}"') for path, text in sources.items())
    return f"<files>\n{blocks}\n</files>"


def findings_message(sources: dict[str, str], note: str) -> str:
    return files_block(sources) + (("\n" + inside("note", note)) if note.strip() else "")


async def find(model: Model, sources: dict[str, str], note: str) -> FindingsAnswer:
    return await model.ask(FindingsAnswer, "project_findings", findings_message(sources, note), 6000)


async def check_reasons(model: Model, findings: list[Finding]) -> set[str]:
    """Keep only decisions with evidence for their reason."""
    with_reason = [f for f in findings if f.reason]
    if not with_reason:
        return set()
    listed = "\n".join(json.dumps({"id": f.id, "decision": f.name, "passage": f.reason.quote}, ensure_ascii=False) for f in with_reason)
    answer = await model.ask(ReasonCheckAnswer, "project_reasons", inside("decisions", listed), 2000)
    return {v.id for v in answer.verdicts if v.states_why}


def _finding_line(f: Finding) -> str:
    entry = {"id": f.id, "kind": f.kind, "name": f.name, "file": f.file, "quoted": f.quote} | ({"why": f.reason.quote} if f.reason else {})
    return json.dumps(entry, ensure_ascii=False)


async def write_chain(model: Model, chain: str, findings: list[Finding], *, sources: dict[str, str], note: str, already_asked: list[str],
                      count: int) -> list[QuestionAnswer]:
    parts = [inside("chain", f"{chains.TITLES[chain]} ({chain}). Questions wanted: {count}. Each asks about {chains.ANGLES[chain]}."),
             inside("findings", "\n".join(map(_finding_line, findings))), files_block(sources)]
    if note.strip():
        parts.append(inside("my_part", note))
    if already_asked:
        parts.append(inside("already_asked", "\n".join(f"{n}. {q}" for n, q in enumerate(already_asked, 1))))
    answer = await model.ask(QuestionsAnswer, "project_questions", "\n".join(parts), 8000)
    return answer.questions


async def rewrite(model: Model, question: str, reason: str) -> str:
    """Correct the learner’s grammar without adding project facts."""
    user = "\n".join([inside("question", question), inside("reason", reason)])
    return (await model.ask(RewriteAnswer, "project_my_reason", user, 2000)).answer
