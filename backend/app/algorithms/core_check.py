"""
core_check.py - is a core file sound enough to be copied into people's roadmaps (pure functions).

Why this file exists:
- One mistake in a core reaches every learner who gets it. Everything code can check is checked here, and a core with a single problem cannot be
  published. What code cannot check (missing topics, wrong facts) stays the owner's job.

A problem stops publishing. A warning is listed for a person to look at.
"""
import json
import re

from pydantic import ValidationError

from app.algorithms import curated_check
from app.algorithms.core_match import name_key
from app.algorithms.toposort import find_cycle
from app.schemas.cores import CoreFile

CONCEPT_ID_MAX, MODULE_ID_MAX = 80, 60                  # with the subject in front, as a copy stores them
# Wording that only made sense in the roadmap a core was cut from: a role, job postings, or that roadmap's stages.
ROLE_WORDING = re.compile(r"\bjob[ -]?postings?\b|\b\d+ (of \d+ )?postings\b|\broadmap\b|\broadmap\.sh\b|\bthis stage\b|\bstage \d+\b|"
                          r"\bjob description\b", re.IGNORECASE)
RESEARCH_WORDING = re.compile(r"\binterview (report|guide)s?\b|\bpostings?\b", re.IGNORECASE)     # often fine: looked at by a person
_SHOWN_FIELDS = ("title", "description", "why_it_matters", "relates_to", "why_next", "note", "key_terms", "questions", "practice", "helps_first")


def read(text: str) -> tuple[CoreFile | None, list[str]]:
    """(the core, []) or (None, why it cannot be read)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, [f"Not a JSON file: line {exc.lineno}, column {exc.colno}: {exc.msg}."]
    try:
        return CoreFile.model_validate(data), []
    except ValidationError as exc:
        return None, [f"{'.'.join(str(part) for part in e['loc']) or '(file)'}: {e['msg']}" for e in exc.errors()[:50]]


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _texts(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _texts(inner)


def _repeated(values) -> list[str]:
    seen, out = set(), []
    for value in values:
        if value in seen and value not in out:
            out.append(value)
        seen.add(value)
    return out


def problems(core: CoreFile, *, must_share: float, private_terms: list[str]) -> list[str]:
    out: list[str] = []
    keys = [name_key(n) for n in core.accepted_names]
    if not all(keys):
        out.append("An accepted name has no letters or digits.")
    if _repeated(keys):
        out.append(f"Accepted names that are the same once compared: {_repeated(keys)}.")
    if name_key(core.title) not in keys:
        out.append(f"The title '{core.title}' is not one of the accepted names.")

    module_ids = [m.id for m in core.modules]
    ids = [c.id for c in core.concepts]
    for what, repeated in (("module ids", _repeated(module_ids)), ("topic ids", _repeated(ids)),
                           ("topic titles", _repeated([name_key(c.title) for c in core.concepts]))):
        if repeated:
            out.append(f"Repeated {what}: {repeated}.")
    known, used = set(ids), {c.module for c in core.concepts}
    for module in core.modules:
        if module.id not in used:
            out.append(f"Module '{module.id}' has no topics.")
        if len(f"{core.subject}.{module.id}") > MODULE_ID_MAX:
            out.append(f"Module id '{module.id}' is too long for a copy.")

    edges = []
    for concept in core.concepts:
        where = f"'{concept.id}'"
        if concept.module not in module_ids:
            out.append(f"{where} names the unknown module '{concept.module}'.")
        if len(f"{core.subject}.{concept.id}") > CONCEPT_ID_MAX:
            out.append(f"{where}: the id is too long for a copy.")
        for other in [*concept.prerequisites, *(r.concept for r in concept.related)]:
            if other == concept.id:
                out.append(f"{where} points at itself.")
            elif other not in known:
                out.append(f"{where} links to '{other}', which is not in this core (a topic of another subject belongs in helps_first).")
        edges += [(before, concept.id) for before in concept.prerequisites if before in known and before != concept.id]
        if not concept.questions:
            out.append(f"{where} has no interview question.")
        out += _video_problems(core, concept)
        for article in (r for r in concept.resources if r.type == "article"):
            if not article.url.startswith(("https://", "http://")):
                out.append(f"{where}: an article address must start with https:// or http://.")

    cycle = None if _repeated(ids) else find_cycle(ids, edges)
    if cycle:
        out.append("Prerequisites go in a circle: " + " -> ".join(cycle) + ".")
    must = sum(c.priority == "must" for c in core.concepts)
    if must > must_share * len(core.concepts):
        out.append(f"{must} of {len(core.concepts)} topics are must-know; at most {int(must_share * len(core.concepts))} "
                   f"({must_share:.0%}) may be.")
    ids_used = {r.youtube_id for c in core.concepts for r in c.resources if r.type == "video"}
    if extra := sorted(set(core.videos) - ids_used):
        out.append(f"Videos that no topic uses: {extra}.")

    for where, text in shown_texts(core):
        found = ROLE_WORDING.search(text)
        if found:
            out.append(f"{where} speaks of a role, job postings or a stage: '{found.group(0)}'.")
    report = curated_check.Report()
    curated_check.check_private(core.model_dump(mode="json"), private_terms, report)
    return out + [f"{f.where}: {f.problem}" for f in report.must]


def _video_problems(core: CoreFile, concept) -> list[str]:
    out = []
    for video in (r for r in concept.resources if r.type == "video"):
        known = core.videos.get(video.youtube_id)
        where = f"'{concept.id}', video {video.youtube_id}"
        if known is None:
            out.append(f"{where}: its title, channel and length are missing from 'videos'.")
        elif (video.start_s is None) != (video.end_s is None):
            out.append(f"{where}: give both a start and an end, or neither.")
        elif video.start_s is not None and not video.start_s < video.end_s <= known.duration_s:
            out.append(f"{where}: {video.start_s} to {video.end_s} is not inside the video ({known.duration_s} s).")
    return out


def shown_texts(core: CoreFile):
    """(where, text) for everything a learner reads that was written for the core (video titles are YouTube's own words)."""
    for name in ("title", "covers", "not_covered", "outcome"):
        yield f"the core's {name}", getattr(core, name)
    if core.project:
        for text in _texts(core.project.model_dump(mode="json")):
            yield "the project", text
    for module in core.modules:
        yield f"module '{module.id}'", module.title
    for concept in core.concepts:
        data = concept.model_dump(mode="json")
        for name in _SHOWN_FIELDS:
            for text in _texts(data.get(name)):
                yield f"'{concept.id}' ({name})", text
        for resource in concept.resources:
            yield f"'{concept.id}' (a resource's summary)", resource.summary


def warnings(core: CoreFile, previous: CoreFile | None = None) -> list[str]:
    out = []
    for where, text in shown_texts(core):
        found = RESEARCH_WORDING.search(text)
        if found and not ROLE_WORDING.search(text):
            out.append(f"{where}: check the wording '{found.group(0)}'.")
    if previous:
        gone = sorted({c.id for c in previous.concepts} - {c.id for c in core.concepts})
        if gone:
            out.append(f"Topic ids of the published version that are no longer here: {gone}. Ids should stay the same.")
    without = [c.id for c in core.concepts if not c.resources]
    if without:
        out.append(f"{len(without)} topics have no video and no article.")
    return out
