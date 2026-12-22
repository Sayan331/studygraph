"""
eval_core.py - the arithmetic of the evaluation: matching concepts to a gold list, and the numbers computed from a finished roadmap.

Why this file exists: these are pure functions (no database, no network), so they can be tested exactly. `run_eval.py` does the reading and writing.

How a generated concept is matched to a gold concept:
  1. Exact: a gold name or alias equals the generated title, after lower-casing and removing punctuation. A part in brackets counts as
     its own name, so "Retrieval-Augmented Generation (RAG)" matches both "retrieval augmented generation" and "rag".
  2. Otherwise by meaning: the local embedding model compares "name. aliases. description" with "title. description. key terms".
  Pairs are taken best first, and each gold and each generated concept is used at most once. A suggestion is only a suggestion:
  a person confirms or corrects every row in the review file, and the reported recall comes from those verdicts.

How recall is scored:
  - Every gold concept has a tier: "core" (found in both of its sources) or "extended" (found in one).
  - The headline is core recall; full recall (both tiers) is reported beside it, with the number of concepts in the roadmap.
  - In the review, one generated concept may be given to several gold concepts, if it really teaches each one.
  - The totals and tiers come from the gold list, never from the review file, which must have each gold concept exactly once.
"""
import math
import random
import re
from dataclasses import dataclass, field

# Similarity of the local embedding model (bge-small: related texts around 0.8, unrelated around 0.45). Not calibrated for this use: every row is reviewed.
TIERS = ("core", "extended")
SIMILAR = 0.80          # "similar": suggested, and counted in the provisional number
WEAK = 0.65             # "weak": shown as a suggestion, not counted until confirmed
GOOD_COVERAGE = 2.0     # the judge's scale: 2 = explains the concept reasonably
ALTERNATIVES = 3


@dataclass(frozen=True)
class Gold:
    id: str
    name: str
    aliases: tuple[str, ...] = ()
    description: str = ""
    tier: str = "core"


@dataclass(frozen=True)
class Concept:
    slug: str
    title: str
    description: str = ""
    key_terms: tuple[str, ...] = ()


@dataclass
class Match:
    gold: Gold
    slug: str = ""                  # '' = no suggestion
    method: str = "none"            # exact | similar | weak | none
    similarity: float = 0.0
    alternatives: list[tuple[str, float]] = field(default_factory=list)      # (slug, similarity), best first


def parse_gold(data: dict) -> list[Gold]:
    """The gold file as objects. Raises ValueError with every problem found."""
    items, problems, seen = [], [], set()
    for n, raw in enumerate(data.get("concepts") or [], start=1):
        gid, name = str(raw.get("id", "")).strip(), str(raw.get("name", "")).strip()
        if not gid or not name:
            problems.append(f"concept {n}: needs both 'id' and 'name'")
        elif gid in seen:
            problems.append(f"concept {n}: id '{gid}' is used twice")
        tier = str(raw.get("tier", "")).strip()
        if tier not in TIERS:
            problems.append(f"concept {n}: 'tier' must be one of {', '.join(TIERS)}")
        seen.add(gid)
        items.append(Gold(gid, name, tuple(str(a).strip() for a in raw.get("aliases", []) if str(a).strip()),
                          str(raw.get("description", "")).strip(), tier))
    if not items:
        problems.append("no concepts in the file")
    if problems:
        raise ValueError("; ".join(problems))
    return items


def normalise(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", name.lower()).split())


def name_variants(name: str) -> set[str]:
    inside = re.findall(r"\(([^)]*)\)", name)
    outside = re.sub(r"\([^)]*\)", " ", name)
    return {v for v in (normalise(n) for n in [name, outside, *inside]) if v}


def gold_text(g: Gold) -> str:
    return ". ".join(p for p in (g.name, ", ".join(g.aliases), g.description) if p)


def concept_text(c: Concept) -> str:
    return ". ".join(p for p in (c.title, c.description, ", ".join(c.key_terms)) if p)


def cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


def match(gold: list[Gold], concepts: list[Concept], gold_vectors: list[list[float]], concept_vectors: list[list[float]]) -> list[Match]:
    sims = [[cosine(g, c) for c in concept_vectors] for g in gold_vectors]
    exact = set()
    for i, g in enumerate(gold):
        names = set().union(*(name_variants(n) for n in (g.name, *g.aliases)))
        exact.update((i, j) for j, c in enumerate(concepts) if names & name_variants(c.title))
    result = [Match(g) for g in gold]
    used: set[int] = set()
    pairs = sorted(((i, j) for i in range(len(gold)) for j in range(len(concepts))),
                   key=lambda p: (p not in exact, -sims[p[0]][p[1]], gold[p[0]].id, concepts[p[1]].slug))
    for i, j in pairs:
        score = sims[i][j]
        if result[i].slug or j in used or ((i, j) not in exact and score < WEAK):
            continue
        result[i].slug, result[i].similarity = concepts[j].slug, round(score, 3)
        result[i].method = "exact" if (i, j) in exact else "similar" if score >= SIMILAR else "weak"
        used.add(j)
    for i, m in enumerate(result):
        best = sorted(range(len(concepts)), key=lambda j: (-sims[i][j], concepts[j].slug))[:ALTERNATIVES]
        m.alternatives = [(concepts[j].slug, round(sims[i][j], 3)) for j in best]
    return result


def recall(rows: list[dict], concepts: list[Concept], gold: list[Gold]) -> dict:
    """Recall from the review rows ({gold_id, suggested_slug, method, verdict}) against the gold list.

    verdict: 'y' = the suggestion is right; 'n' = no generated concept covers it; a slug or title = that one covers it; '' = not reviewed
    (counted only for 'exact' and 'similar' suggestions, and the result is then marked as provisional).
    """
    by_name = {c.slug.lower(): c.slug for c in concepts} | {normalise(c.title): c.slug for c in concepts}
    matched: dict[str, str] = {}
    missed, unreviewed, problems = [], 0, []
    ids = [row["gold_id"] for row in rows]
    known = {g.id for g in gold}
    problems += [f"{g.id}: missing from the review file" for g in gold if g.id not in ids]
    problems += [f"{gid}: not in the gold list" for gid in sorted(set(ids) - known)]
    problems += [f"{gid}: more than one row in the review file" for gid in sorted(known) if ids.count(gid) > 1]
    for row in rows:
        gid, verdict = row["gold_id"], str(row.get("verdict", "")).strip()
        slug = ""
        if verdict.lower() in ("y", "yes"):
            slug = row.get("suggested_slug", "")
            if not slug:
                problems.append(f"{gid}: verdict 'y' but there is no suggestion")
        elif verdict.lower() in ("n", "no"):
            pass
        elif verdict:
            slug = by_name.get(verdict.lower()) or by_name.get(normalise(verdict), "")
            if not slug:
                problems.append(f"{gid}: '{verdict}' is not a slug or title of this roadmap")
        else:
            unreviewed += 1
            if row.get("method") in ("exact", "similar"):
                slug = row.get("suggested_slug", "")
        if slug:
            matched[gid] = slug
        else:
            missed.append(gid)
    if problems:
        raise ValueError("; ".join(problems))
    used = list(matched.values())
    core_ids = [g.id for g in gold if g.tier == "core"]
    core_matched = sum(1 for gid in core_ids if gid in matched)
    return {"core_recall": round(core_matched / len(core_ids), 3) if core_ids else 0.0,
            "full_recall": round(len(matched) / len(gold), 3) if gold else 0.0,
            "concepts_in_roadmap": len(concepts),
            "core_matched": core_matched, "core_gold": len(core_ids), "full_matched": len(matched), "full_gold": len(gold),
            "reviewed": unreviewed == 0, "unreviewed_rows": unreviewed, "missed": missed,
            "generated_matching_no_gold": len({c.slug for c in concepts} - set(used)),
            "generated_covering_several_gold": sum(1 for s in set(used) if used.count(s) > 1)}


def order_violations(positions: dict[str, int], prerequisites: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Prerequisite edges (learn first, learn after) that the study order gets wrong. A concept missing from the order counts as wrong."""
    return [(a, b) for a, b in prerequisites if a not in positions or b not in positions or positions[a] >= positions[b]]


def coverage(steps: list[dict]) -> dict:
    """steps: {slug, built, segments (shown to the learner), has_article}. A concept is covered by a shown segment the judge scored 2 or more."""
    total = len(steps)
    video = [s for s in steps if any(g["coverage"] >= GOOD_COVERAGE for g in s["segments"])]
    rest = [s for s in steps if s not in video]
    article = sum(1 for s in rest if s["has_article"])
    return {"concepts": total, "prepared": sum(1 for s in steps if s["built"]), "with_good_video": len(video),
            "video_coverage": round(len(video) / total, 3) if total else 0.0,
            "article_only": article, "neither": len(rest) - article}


def _union_seconds(ranges: list[tuple[float, float]]) -> float:
    total, end = 0.0, -1.0
    for start, stop in sorted(ranges):
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return total


def watch_time(segments: list[dict], durations: dict[str, int | None], relevant: set[str] = frozenset()) -> dict:
    """Minutes to watch the shown segments (a stretch shared by several concepts counts once) against watching videos in full.

    Two baselines: only the videos the path uses (`saved_share`, the cautious one), and every video that had a good segment for some concept
    (`saved_share_vs_all_relevant`). Videos of unknown length are left out and counted."""
    ranges: dict[str, list[tuple[float, float]]] = {}
    for s in segments:
        ranges.setdefault(s["youtube_id"], []).append((s["start_s"], s["end_s"]))
    known = {v: r for v, r in ranges.items() if durations.get(v)}
    targeted = sum(_union_seconds(r) for r in known.values())
    full = sum(durations[v] for v in known)
    every = {v for v in set(relevant) | set(ranges) if durations.get(v)}
    full_every = sum(durations[v] for v in every)
    return {"videos": len(known), "videos_of_unknown_length": len(ranges) - len(known), "segment_minutes": round(targeted / 60, 1),
            "full_video_minutes": round(full / 60, 1), "saved_share": round(1 - targeted / full, 3) if full else 0.0,
            "relevant_videos": len(every), "all_relevant_minutes": round(full_every / 60, 1),
            "saved_share_vs_all_relevant": round(1 - targeted / full_every, 3) if full_every else 0.0}


COUNTS = ("llm_calls", "strong_calls", "failed_calls", "tokens_out", "thinking_tokens", "credits_used", "web_credits_used", "youtube_searches", "units_used")


def cost(jobs: list[dict]) -> dict:
    """jobs: {kind, status, seconds, counts}. Totals cover every job, failed ones too (they spent); time covers finished jobs only."""
    totals = {k: sum(int(j["counts"].get(k) or 0) for j in jobs) for k in COUNTS}
    done = [j for j in jobs if j["status"] == "done"]
    return {"jobs": len(jobs), "jobs_not_done": len(jobs) - len(done), "seconds_of_done_jobs": sum(int(j["seconds"]) for j in done),
            **totals, "input_tokens": "not recorded"}


def pick_segments(steps: list[dict], count: int, seed: int) -> list[dict]:
    """A repeatable random sample of different shown stretches, each with the first concept it is shown for."""
    seen, pool = set(), []
    for step in steps:
        for s in step["segments"]:
            key = (s["youtube_id"], int(s["start_s"]), int(s["end_s"]))
            if key not in seen:
                seen.add(key)
                pool.append({**s, "slug": step["slug"], "concept": step["title"]})
    return pool if len(pool) <= count else random.Random(seed).sample(pool, count)


def ratings_summary(rows: list[dict]) -> dict:
    """rows: {rating}. 0-3 on the judge's own scale; blank = not rated yet."""
    values, problems = [], []
    for n, row in enumerate(rows, start=1):
        text = str(row.get("rating", "")).strip()
        if not text:
            continue
        if text not in ("0", "1", "2", "3"):
            problems.append(f"row {n}: rating must be 0, 1, 2 or 3, not '{text}'")
        else:
            values.append(int(text))
    if problems:
        raise ValueError("; ".join(problems))
    return {"segments": len(rows), "rated": len(values), "mean_rating": round(sum(values) / len(values), 2) if values else None,
            "share_2_or_more": round(sum(1 for v in values if v >= 2) / len(values), 3) if values else None}
