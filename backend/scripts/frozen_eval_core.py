"""
frozen_eval_core.py - the rules of the planner comparison: the run order, what counts as a run, the page blocker, the judge packets
and the pass rule.

Why this file exists: every rule of the comparison is fixed before the first run, so each one is a plain function that can be tested with
made-up data. Nothing here calls a model, opens a database or reads a file.

The comparison: the old and the new planner each plan two subjects three times (12 runs). Two judges then read one packet per finished
plan, without being told which planner wrote it, and the pass rule is applied in code.
"""
import csv
import io
import random
import re
from urllib.parse import urlparse

from scripts.eval_core import Concept, Gold, order_violations, recall

SUBJECTS = {"os": "Operating Systems", "sql": "SQL and database indexing"}
PLANNERS = ("old", "new")
REPEATS = 3
MAX_TRIES = 3                    # tries of one run that may fall back before a person has to decide
TAVILY_CAP = 100                 # web-search credits for the whole comparison
FINISHED_NEW_NEEDED = 5          # of the 6 runs of the new planner
JUDGES = ("judge-a", "judge-b")
# The names of the answer shapes that a planner asks of the strong model: the old planner's outline; the new planner's areas and editor.
STRONG_STEPS = frozenset({"ConceptOutline", "AreaList", "Editor"})

# A run ends in one of these. Only the first two count.
FINISHED, UNFINISHED, FELL_BACK, PAUSED = "finished", "unfinished", "fell_back", "paused"
NOT_THE_PLANNER = {"auth", "connection", "internal", None}      # failures of the key, this computer or the code: not a result

WHY_PAUSED = {
    "daily_limit": "The free limit for today is reached. Run the same command again after it resets.",
    "bad_key": "The provider rejected the key.",
    "no_connection": "The provider could not be reached. Check the connection, then run the same command again.",
    "tavily_limit": f"The limit of {TAVILY_CAP} web-search credits is reached. The comparison cannot go on without a new decision.",
    "search_failed": "A web search failed. Run the same command again later.",
    "changed": "REFUSED: the frozen copy is no longer as recorded. Put it back, then run the same command again.",
    "wrong_model": "A step asked for a model that the comparison does not allow. This is a fault: nothing more was sent.",
    "auth": "The provider rejected the key.",
    "connection": "The provider could not be reached. Check the connection, then run the same command again.",
    "internal": "An unexpected error in the code or on this computer. See the log before going on.",
    "interrupted": "Stopped before the end. Run the same command again to continue.",
}


def run_ids() -> list[str]:
    """The 12 runs in the order they are made. The planners take turns, so a busy day does not hurt only one of them."""
    return [f"{subject}-{planner}-{n}" for n in range(1, REPEATS + 1) for subject in SUBJECTS for planner in PLANNERS]


def run_parts(run_id: str) -> tuple[str, str, int]:
    subject, planner, number = run_id.split("-")
    return subject, planner, int(number)


def outcome(stop: str, job_status: str | None, error_kind: str | None) -> tuple[str, str]:
    """(status, reason) of one sitting. `stop` = why the runner itself refused to go on, "" if it did not."""
    if stop == FELL_BACK:
        return FELL_BACK, "a strong step got no answer from the strong model"
    if stop:
        return PAUSED, stop
    if job_status == "done":
        return FINISHED, ""
    if error_kind in NOT_THE_PLANNER:
        return PAUSED, error_kind or "interrupted"
    return UNFINISHED, error_kind


def next_try(runs: dict) -> tuple[str, dict | None] | None:
    """The first run that still needs work: (run id, the try to continue, or None for a new try). None when all 12 are settled.
    A run with MAX_TRIES fallen-back tries is returned as ("stuck:<run id>", None): a person has to decide."""
    for run_id in run_ids():
        tries = runs.get(run_id, {}).get("tries", [])
        if tries and tries[-1]["status"] in (FINISHED, UNFINISHED):
            continue
        if sum(t["status"] == FELL_BACK for t in tries) >= MAX_TRIES:
            return f"stuck:{run_id}", None
        return run_id, (tries[-1] if tries and tries[-1]["status"] != FELL_BACK else None)
    return None


def strong_step_answered_by_another(entries: list[dict], strong_model: str) -> bool:
    """Read from a try's request log: was any strong step answered by another model? A run like that does not count."""
    return any(e.get("ok") and e["step"].split()[0] in STRONG_STEPS and e["model"] != strong_model for e in entries)


# ---------- The page blocker ----------

_URL = re.compile(r"https?://[^\s<>()\[\]\"'`|]+", re.IGNORECASE)
_BARE = re.compile(r"(?<![\w./@-])(?:[a-z0-9-]+\.)+(?:com|org|net|edu|gov|io|in|info|dev|uk)(?![\w-])", re.IGNORECASE)


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def blocked_sites(text: str) -> set[str]:
    """Every website named in a text, as full addresses or bare site names. The whole site is blocked, which covers every page and every
    version of a page on it."""
    hosts = {host_of(url) for url in _URL.findall(text)}
    hosts |= {name.lower().removeprefix("www.") for name in _BARE.findall(_URL.sub(" ", text))}
    return hosts - {""}


def is_blocked(url: str, sites: set[str]) -> bool:
    host = host_of(url)
    return not host or any(host == site or host.endswith("." + site) for site in sites)      # an address we cannot read is dropped too


# ---------- Judge packets ----------

def build_packet(subject: str, concepts: list[dict], gold: list[Gold], seed: int) -> tuple[str, dict]:
    """(the text for a judge, the key that turns its numbers back into names). `concepts` in study order: {slug, title, description,
    key_terms}. The gold items are shuffled and renamed, so neither their order nor their ids can hint at anything."""
    shuffled = gold[:]
    random.Random(seed).shuffle(shuffled)
    key = {"concepts": {f"A{n}": c["slug"] for n, c in enumerate(concepts, start=1)},
           "gold": {f"G{n}": g.id for n, g in enumerate(shuffled, start=1)}}
    lines = [
        "# Judging task", "",
        f'Below are two lists about the subject "{subject}": A, the {len(concepts)} concepts of a study roadmap, and B, {len(gold)} '
        "reference concepts. Use only these two lists. There are three parts to answer.", "",
        "## PART 1: which roadmap concept teaches each reference concept",
        "1. For each reference concept in list B, choose the ONE roadmap concept in list A that really teaches it, or NONE.",
        '2. "Really teaches" means: a learner who studied that roadmap concept could answer a basic interview question on the reference concept.',
        "3. A passing mention is not enough. If unsure, choose NONE.",
        "4. The same roadmap concept may be used for more than one reference concept.", "",
        "## PART 2: roadmap concepts that do not belong",
        f'List every concept of list A that is off the subject or padding: an interview on "{subject}" for a first job would not ask about '
        "it. It belongs to another subject, or it is filler (introductions, careers, revision), or it is setup that teaches nothing of the "
        "subject. A few basics without which the subject cannot be understood (at most 5) do not count. List B does not decide this: a "
        "concept can belong to the subject without being in list B.", "",
        "## PART 3: repeats in the roadmap",
        "List every group of concepts of list A that teach the same lesson, so that a learner who studied one of them would learn nothing "
        "new from the others. Related or neighbouring topics are not repeats.", "",
        "## Output",
        "Reply with only the three parts below, no other text, no citations. Reasons are at most 15 words.", "",
        "PART 1",
        f"(exactly one line for each of the {len(gold)} reference concepts: G-number,A-number or NONE,reason)",
        "PART 2",
        "(one line each: A-number,reason ... or the single word NONE)",
        "PART 3",
        "(one line for each group: A-number,A-number ... or the single word NONE)", "",
        "## List A: the roadmap concepts", "",
    ]
    for n, c in enumerate(concepts, start=1):
        lines += [f"### A{n}. {c['title']}", f"Description: {c['description']}", f"Key terms: {', '.join(c['key_terms'])}", ""]
    lines += ["## List B: the reference concepts", ""]
    for n, g in enumerate(shuffled, start=1):
        lines += [f"### G{n}. {g.name}", f"Also called: {', '.join(g.aliases) or '(none)'}", f"Description: {g.description}", ""]
    return "\n".join(lines), key


# Marks that chat tools add to a reply when they cite something.
_CITATION = re.compile("\ue200.*?\ue201|:contentReference\\[oaicite:\\d+\\]\\{index=\\d+\\}|【[^】]*】|\\[cite[^\\]]*\\]|[\ue000-\uf8ff]",
                       re.DOTALL)
_PART = re.compile(r"^[#*\s]*PART\s*([123])\b", re.IGNORECASE)


def parse_answer(text: str, key: dict) -> dict:
    """A judge's reply as {match: {G: A or None}, off: {A}, repeats: {pairs of A}}. Raises ValueError listing every problem by line number
    only: the reply names reference concepts, so its words are not repeated."""
    match: dict[str, str | None] = {}
    off: set[str] = set()
    pairs: set[frozenset] = set()
    problems, seen_parts, part = [], set(), 0
    for number, raw in enumerate(_CITATION.sub("", text).splitlines(), start=1):
        line = raw.strip().strip("`").strip()
        if not line:
            continue
        heading = _PART.match(line)
        if heading:
            part = int(heading.group(1))
            seen_parts.add(part)
            continue
        if not part or line.startswith(("(", "#")):
            continue
        cells = [c.strip().strip("*`").strip() for c in next(csv.reader(io.StringIO(line), skipinitialspace=True))]
        if part == 1:
            if cells[0].lower().startswith(("gold", "g-number", "reference")):
                continue
            gold_id, concept = cells[0].upper(), cells[1].upper() if len(cells) > 1 else ""
            if gold_id not in key["gold"]:
                problems.append(f"line {number}: not a reference number")
            elif gold_id in match:
                problems.append(f"line {number}: this reference number appears twice")
            elif concept != "NONE" and concept not in key["concepts"]:
                problems.append(f"line {number}: not a roadmap number or NONE")
            else:
                match[gold_id] = None if concept == "NONE" else concept
        elif line.upper().rstrip(".") == "NONE":
            continue
        elif part == 2:
            if cells[0].upper() in key["concepts"]:
                off.add(cells[0].upper())
            else:
                problems.append(f"line {number}: not a roadmap number")
        else:
            group = [a.upper() for a in re.findall(r"\bA\d+\b", line, re.IGNORECASE)]
            if len(set(group)) < 2 or any(a not in key["concepts"] for a in group):
                problems.append(f"line {number}: a group needs at least two different roadmap numbers")
            else:
                pairs |= {frozenset((a, b)) for a in group for b in group if a != b}
    problems += [f"PART {n} is missing" for n in (1, 2, 3) if n not in seen_parts]
    if len(match) < len(key["gold"]):
        problems.append(f"PART 1 answers {len(match)} of {len(key['gold'])} reference concepts")
    if problems:
        raise ValueError("; ".join(problems))
    return {"match": match, "off": off, "repeats": pairs}


def disagreements(a: dict, b: dict) -> list[str]:
    """Reference numbers on which the two judges chose differently."""
    return sorted((g for g in a["match"] if a["match"][g] != b["match"][g]), key=lambda g: int(g[1:]))


def repeats_to_remove(pairs: set[frozenset]) -> int:
    """How many concepts would go if each group of repeats kept one."""
    parent: dict[str, str] = {}

    def root(x: str) -> str:
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x

    removed = 0
    for a, b in (sorted(p) for p in pairs):
        if root(a) != root(b):
            parent[root(a)] = root(b)
            removed += 1
    return removed


# ---------- Scoring ----------

def score_plan(plan: dict, gold: list[Gold], key: dict, a: dict, b: dict, decided: dict[str, str | None]) -> dict:
    """The numbers of one finished plan. Matches: where the judges agree, else what the person decided. Off-subject and repeats: only
    what BOTH judges flagged (each judge's own count is kept beside it)."""
    matches = {g: a["match"][g] if a["match"][g] == b["match"][g] else decided[g] for g in a["match"]}
    rows = [{"gold_id": key["gold"][g], "suggested_slug": "", "method": "none",
             "verdict": key["concepts"][concept] if concept else "n"} for g, concept in matches.items()]
    concepts = [Concept(c["slug"], c["title"]) for c in plan["concepts"]]
    result = recall(rows, concepts, gold)
    positions = {slug: n for n, slug in enumerate(plan["order"])}
    off = a["off"] & b["off"]
    return {"concepts": len(concepts), "core_matched": result["core_matched"], "core_gold": result["core_gold"],
            "full_matched": result["full_matched"], "full_gold": result["full_gold"],
            "violations": len(order_violations(positions, [tuple(e) for e in plan["prerequisites"]])),
            "off_subject": len(off), "off_subject_by_judge": [len(a["off"]), len(b["off"])],
            "off_subject_share": round(len(off) / len(concepts), 3) if concepts else 0.0,
            "repeats": repeats_to_remove(a["repeats"] & b["repeats"]),
            "repeats_by_judge": [repeats_to_remove(a["repeats"]), repeats_to_remove(b["repeats"])],
            "judges_agreed": len(matches) - len(disagreements(a, b))}


def pass_rule(results: dict[str, dict]) -> dict:
    """The frozen rule, on all 12 runs. `results[run id]`: {finished, core_matched, core_gold, full_matched, full_gold, violations};
    an unfinished run has 0 matched. The new planner passes only if every rule holds."""
    if sorted(results) != sorted(run_ids()):
        raise ValueError("the rule needs all 12 runs")

    def total(subject: str, planner: str, field: str) -> int:
        return sum(results[f"{subject}-{planner}-{n}"][field] for n in range(1, REPEATS + 1))

    def mean(subject: str, planner: str, kind: str) -> float:
        return round(total(subject, planner, f"{kind}_matched") / total(subject, planner, f"{kind}_gold"), 3)

    rules = []
    for subject, name in SUBJECTS.items():       # whole numbers are compared (same reference list, same number of runs), not rounded means
        for kind, needs, holds in (("core", "at least equal", total(subject, "new", "core_matched") >= total(subject, "old", "core_matched")),
                                   ("full", "higher", total(subject, "new", "full_matched") > total(subject, "old", "full_matched"))):
            rules.append({"rule": f"{name}: mean {kind} recall of the new planner {needs}", "passed": holds,
                          "old": mean(subject, "old", kind), "new": mean(subject, "new", kind)})
    new = [r for run_id, r in results.items() if run_parts(run_id)[1] == "new"]
    wrong = sum(r["violations"] for r in new)
    rules.append({"rule": "0 order violations in every run of the new planner", "passed": wrong == 0, "new": wrong})
    finished = sum(r["finished"] for r in new)
    rules.append({"rule": f"at least {FINISHED_NEW_NEEDED} of {len(new)} runs of the new planner finish in time",
                  "passed": finished >= FINISHED_NEW_NEEDED, "new": finished})
    return {"passed": all(r["passed"] for r in rules), "rules": rules}
