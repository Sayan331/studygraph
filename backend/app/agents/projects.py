"""
projects.py - the four model steps of a project: find things, check the stated reasons, write one chain of questions, rewrite one answer.

Why this file exists:
- Each step is one small request on the light model, with a fixed answer shape. The model has no tools: it cannot open a file, follow a link
  or ask for anything; it only answers about the text it was given.
- All project text goes inside tags in the user message. Text that tries to look like one of those tags is defused, so a README cannot "close"
  its block and speak as an instruction.
"""
import json
import re
from dataclasses import dataclass

from app.llm.gateway import Patience
from app.llm.prompts import load_prompt
from app.llm.structured import generate_structured
from app.schemas.projects import (Finding, FindingsAnswer, QuestionAnswer, QuestionsAnswer, ReasonCheckAnswer, RewriteAnswer)
from app.algorithms import chains

_OUR_TAGS = re.compile(r"(?i)<(?=\s*/?\s*(?:files|file|note|decisions|chain|findings|project_files|my_part|answers|already_asked|question|found|"
                       r"old_answer|reason)\b)")


def inside(tag: str, text: str, attributes: str = "") -> str:
    """`text` wrapped in <tag>; a look-alike tag inside it is turned into a harmless character."""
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


def findings_message(sources: dict[str, str], note: str) -> str:
    blocks = "\n".join(inside("file", text, f' path="{path.replace(chr(34), "")}"') for path, text in sources.items())
    return f"<files>\n{blocks}\n</files>" + (("\n" + inside("note", note)) if note.strip() else "")


async def find(model: Model, sources: dict[str, str], note: str) -> FindingsAnswer:
    return await model.ask(FindingsAnswer, "project_findings", findings_message(sources, note), 6000)


async def check_reasons(model: Model, findings: list[Finding]) -> set[str]:
    """The ids of decisions whose passage really states why. No passage to check: no request."""
    with_reason = [f for f in findings if f.reason]
    if not with_reason:
        return set()
    listed = "\n".join(json.dumps({"id": f.id, "decision": f.name, "passage": f.reason.quote}, ensure_ascii=False) for f in with_reason)
    answer = await model.ask(ReasonCheckAnswer, "project_reasons", inside("decisions", listed), 2000)
    return {v.id for v in answer.verdicts if v.states_why}


def _finding_line(f: Finding) -> str:
    entry = {"id": f.id, "kind": f.kind, "name": f.name, "file": f.file, "quoted": f.quote} | ({"why": f.reason.quote} if f.reason else {})
    return json.dumps(entry, ensure_ascii=False)


async def write_chain(model: Model, chain: str, findings: list[Finding], *, files: list[str], own_words: str, described: bool,
                      already_asked: list[str], count: int) -> list[QuestionAnswer]:
    """Questions of one kind. `own_words` is the learner's note ("my part"), or their answers for a project without code."""
    parts = [inside("chain", f"{chains.TITLES[chain]} ({chain}). Questions wanted: {count}."),
             inside("findings", "\n".join(map(_finding_line, findings))),
             inside("project_files", "\n".join(files))]
    if own_words.strip():
        parts.append(inside("answers" if described else "my_part", own_words))
    if already_asked:
        parts.append(inside("already_asked", "\n".join(already_asked)))
    answer = await model.ask(QuestionsAnswer, "project_questions", "\n".join(parts), 8000)
    return answer.questions


async def rewrite(model: Model, question: str, finding: Finding | None, old_answer: str, reason: str) -> str:
    found = _finding_line(finding) if finding else "(nothing about this in the files)"
    user = "\n".join([inside("question", question), inside("found", found), inside("old_answer", old_answer), inside("reason", reason)])
    return (await model.ask(RewriteAnswer, "project_my_reason", user, 2000)).answer
