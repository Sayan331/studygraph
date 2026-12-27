"""
frozen_eval.py - the command for the planner comparison: freeze, run, look, build judge packets, score.

Why this file exists:
- The old planner stays the app's default until the new one passes a rule that was fixed before any run. This command makes that test
  repeatable: what is compared is recorded first, and nothing goes on if it changes.
- The test takes days, and other work must go on meanwhile. So it runs from its own copy of the project (a Git "worktree"), fixed at one
  commit, with its own Python packages. New commits, packages or database changes in the main folder do not reach that copy.
- Everything a run produces goes into a folder OUTSIDE the repository (answers, logs, plans, packets, verdicts). Only the tools are code.

Run from the COPY's backend/ with the copy's own Python (.venv\\Scripts\\python.exe), in this order. The steps that make the copy are in the
planner design report. FOLDER is any folder outside both the copy and the main folder.
    python -m scripts.frozen_eval sites                       the sites that will be blocked: check them by eye before freezing
    python -m scripts.frozen_eval freeze  --folder FOLDER     records the commit, the files and the settings (once)
    python -m scripts.frozen_eval run     --folder FOLDER     makes runs until something stops it; the same command continues
    python -m scripts.frozen_eval status  --folder FOLDER     where every run stands
    python -m scripts.frozen_eval packets --folder FOLDER     after all 12 runs: blind judging texts in FOLDER/judging/packets
    python -m scripts.frozen_eval score   --folder FOLDER     after both judges' replies are in FOLDER/judging/answers/judge-a and judge-b

`run` spends real quota: free-tier model requests and at most 100 web-search credits. It never touches the database or transcripts.
The copy holds no settings file and no key: the two keys are read, for the length of the command, from the main folder's own files.
The reference lists are read by code only: no command prints their contents. `sites` prints nothing but the names of the blocked sites.
"""
import argparse
import asyncio
import csv
import hashlib
import json
import logging
import os
import platform
import random
import re
import subprocess
import sys
from functools import lru_cache
from importlib.metadata import distributions
from pathlib import Path

if __name__ == "__main__":          # set before the model libraries are imported, because they read these while importing:
    os.environ.update(LITELLM_MODE="PRODUCTION",                  # read no .env file on their own
                      LITELLM_LOCAL_MODEL_COST_MAP="True",        # use the model data of the installed version, fetch none
                      HF_HUB_OFFLINE="1")                         # use the embedding model's files as they are, fetch none

from dotenv import dotenv_values

from app.llm import gateway
from app.settings import Settings
from scripts import frozen_eval_core as core
from scripts.eval_core import Gold, parse_gold
from scripts.frozen_eval_run import DEADLINES, PROVIDER, intake_for, read_json, read_log, run_next, write_json

ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = ROOT / "evals" / "gold"
EMBEDDER_CACHE = "backend/.cache/fastembed"
EMBEDDER_FILES = EMBEDDER_CACHE + "/**/snapshots/**/*"         # the local model's own files (not in Git)
# Everything that decides what a planner does or how it is scored. Paths under the repository.
FROZEN_FILES = ("backend/app/**/*.py", "backend/config/**/*.md", "backend/config/**/*.yaml", "backend/requirements.txt",
                "backend/requirements.lock", "backend/scripts/frozen_eval*.py", "backend/scripts/eval_core.py",
                *(f"evals/gold/{s}.json" for s in core.SUBJECTS), "evals/gold/README.md", EMBEDDER_FILES)
# The planner asks for these settings before it starts, but a run must never reach a database or a login service.
NO_DATABASE, NO_SUPABASE = "postgresql://unused:unused@127.0.0.1:1/unused", "http://unused.invalid"
BIG_FILE = 1_000_000


class Refused(SystemExit):
    """The command cannot go on; the message says why."""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


# ---------- the frozen copy ----------

def main_folder_of(root: Path) -> Path:
    """The folder a copy was made from: it holds the Git data both share. For the main folder, the folder itself."""
    return Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve().parent


def interpreter_folder() -> Path:
    """Where the running Python and its packages live."""
    return Path(sys.prefix).resolve()


def copy_problems(root: Path) -> list[str]:
    """Why `root` is not a proper frozen copy. Empty = it is."""
    problems = []
    if main_folder_of(root) == root.resolve():
        problems.append("this is the main folder; the test runs from its own copy (git worktree add --detach ...)")
    if subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=root, capture_output=True).returncode == 0:
        problems.append("the copy follows a branch; it must stay on one commit (git worktree add --detach ...)")
    problems += [f"{name} exists: the copy must hold no settings file and no key"
                 for name in (".env", "backend/.env", "backend/.env.dev") if (root / name).exists()]
    if not interpreter_folder().is_relative_to(root.resolve()):
        problems.append("this Python is not the copy's own: use backend\\.venv\\Scripts\\python.exe inside the copy")
    return problems


def read_keys(main: Path) -> tuple[str, str]:
    """(model key, web-search key), read where they already are. Nothing else in those files is used, and nothing is copied."""
    values = []
    for file, name in (("backend/.env.dev", "GEMINI_API_KEY"), ("backend/.env", "TAVILY_API_KEY")):
        value = (dotenv_values(main / file, interpolate=False, encoding="utf-8-sig").get(name) or "").strip()
        if not value:
            raise Refused(f"{name} is not set in {main / file}.")
        values.append(value)
    return values[0], values[1]


def load_gold(subject: str, gold_dir: Path) -> list[Gold]:
    path = gold_dir / f"{subject}.json"
    if not path.is_file():
        raise Refused(f"No reference list for '{subject}'.")
    try:
        return parse_gold(json.loads(path.read_text(encoding="utf-8-sig")))
    except (ValueError, AttributeError) as error:
        raise Refused(f"The reference list '{subject}' cannot be read ({type(error).__name__}).") from None   # its words stay in the file


def load_sites(gold_dir: Path) -> set[str]:
    path = gold_dir / "README.md"
    sites = core.blocked_sites(path.read_text(encoding="utf-8-sig")) if path.is_file() else set()
    if not sites:
        raise Refused("No sites to block were found beside the reference lists.")
    return sites


# ---------- freeze ----------

@lru_cache(maxsize=32)
def _big_digest(path: Path, _size: int, _changed_at: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(path: Path) -> str:
    """The content of a file as one short value. A big file (the embedding model) is read again only when its size or time changes."""
    info = path.stat()
    if info.st_size > BIG_FILE:
        return _big_digest(path, info.st_size, info.st_mtime_ns)
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()          # line endings aside


def installed_packages() -> dict[str, str]:
    """Every package this Python can see, with its version, and Python's own version."""
    found = {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d.version for d in distributions()}
    return dict(sorted(found.items())) | {"python": platform.python_version()}


def fingerprint(root: Path, commit: str, sites: set[str]) -> dict:
    """What is compared: the commit, the content of every file that matters, the installed packages and the settings of the runs."""
    files = {path.relative_to(root).as_posix(): digest(path)
             for pattern in FROZEN_FILES for path in sorted(root.glob(pattern)) if path.is_file()}
    models = gateway.load_models()[PROVIDER]
    prompts = [name.removeprefix("backend/config/prompts/") for name in files if name.startswith("backend/config/prompts/")]
    old = ("profiler.md", "market_analyst.md", "market_analyst_web.md", "architect_outline.md", "architect_details.md")
    return {"commit": commit, "files": files, "packages": installed_packages(), "settings": {
        "provider": PROVIDER,
        "models": {key: models.get(key) for key in ("cheap", "strong", "details_tier", "planner_tier")},
        "model_timeouts": gateway.TIMEOUTS, "retry_waits": gateway.BACKOFF_SECONDS, "job_seconds": DEADLINES,
        "intake": {s: intake_for(s).model_dump(mode="json") for s in core.SUBJECTS},
        "run_order": core.run_ids(), "max_tries": core.MAX_TRIES, "web_search_credit_limit": core.TAVILY_CAP,
        "blocked_sites": len(sites), "blocked_sites_sha256": hashlib.sha256("\n".join(sorted(sites)).encode()).hexdigest(),
        "prompts": {"old": [p for p in old if p in prompts],
                    "new": [p for p in prompts if p.startswith("planner_") or p.startswith("market_analyst")]},
    }}


def changes(frozen: dict, now: dict) -> list[str]:
    """What differs from the record, in words. Empty = nothing."""
    out = [] if frozen["commit"] == now["commit"] else [f"commit {now['commit'][:7]}, recorded {frozen['commit'][:7]}"]
    for name in sorted(set(frozen["files"]) | set(now["files"])):
        if frozen["files"].get(name) != now["files"].get(name):
            out.append(f"file {'added' if name not in frozen['files'] else 'removed' if name not in now['files'] else 'changed'}: {name}")
    for name in sorted(set(frozen["packages"]) | set(now["packages"])):
        was, is_ = frozen["packages"].get(name, "not installed"), now["packages"].get(name, "not installed")
        if was != is_:
            out.append(f"package {name}: {is_}, recorded {was}")
    current = json.loads(json.dumps(now["settings"]))                # as it would be read back from the record
    out += [f"setting changed: {k}" for k in sorted(set(frozen["settings"]) | set(current)) if frozen["settings"].get(k) != current.get(k)]
    return out


def freeze(folder: Path, *, root: Path = ROOT, gold_dir: Path = GOLD_DIR) -> dict:
    target = folder / "frozen.json"
    if target.exists():
        raise Refused(f"{target} already exists. The record is made once.")
    problems = copy_problems(root)
    if problems:
        raise Refused("REFUSED:\n" + "\n".join(f"  {p}" for p in problems))
    dirty = git(root, "status", "--porcelain")
    if dirty:
        raise Refused("Commit first: these differ from the last commit:\n" + dirty)
    if not any(path.is_file() for path in root.glob(EMBEDDER_FILES)):
        raise Refused(f"The embedding model is not in the copy: copy the main folder's {EMBEDDER_CACHE} into it first.")
    for subject in core.SUBJECTS:
        load_gold(subject, gold_dir)
    record = fingerprint(root, git(root, "rev-parse", "HEAD"), load_sites(gold_dir))
    write_json(target, record)
    return record


def differences(folder: Path, *, root: Path = ROOT, gold_dir: Path = GOLD_DIR) -> list[str]:
    """Everything about the copy that is not as recorded, in words. Empty = nothing."""
    frozen = read_json(folder / "frozen.json")
    if frozen is None:
        raise Refused("Nothing is frozen yet: run 'freeze' first.")
    return (copy_problems(root) + changes(frozen, fingerprint(root, git(root, "rev-parse", "HEAD"), load_sites(gold_dir)))
            + [f"not committed in the copy: {line.strip()}" for line in git(root, "status", "--porcelain").splitlines()])


def check_frozen(folder: Path, *, root: Path = ROOT, gold_dir: Path = GOLD_DIR) -> None:
    found = differences(folder, root=root, gold_dir=gold_dir)
    if found:
        raise Refused("REFUSED: what is being compared has changed since it was recorded:\n" + "\n".join(f"  {c}" for c in found))


def guard(folder: Path, *, root: Path = ROOT, gold_dir: Path = GOLD_DIR) -> list[str]:
    """`differences` for a run that is under way: a copy that cannot be checked counts as changed, and nothing is raised."""
    try:
        return differences(folder, root=root, gold_dir=gold_dir)
    except (Exception, Refused) as error:
        return [f"the copy cannot be checked ({type(error).__name__})"]


# ---------- packets ----------

def settled(folder: Path) -> dict[str, dict]:
    """The last try of every run, only when all 12 are settled. A counted run is checked against its own request log first."""
    runs = read_json(folder / "state.json", {"runs": {}})["runs"]
    if core.next_try(runs) is not None:
        raise Refused("Not all 12 runs are settled yet: see 'status'.")
    last = {run_id: runs[run_id]["tries"][-1] for run_id in core.run_ids()}
    strong = gateway.resolve_model(PROVIDER, "strong")
    for run_id, record in last.items():
        log = read_log(folder / "runs" / run_id / f"try{record['n']}")
        if core.strong_step_answered_by_another(log, strong):
            raise Refused(f"{run_id} is marked as counted, but its log shows a strong step answered by another model.")
    return last


def plan_of(folder: Path, run_id: str, record: dict) -> dict:
    return read_json(folder / "runs" / run_id / f"try{record['n']}" / "plan.json")


def packets(folder: Path, *, gold_dir: Path = GOLD_DIR, seed: int | None = None) -> int:
    """One blind text for every finished run, in random order. The key that says which is which is kept apart."""
    judging = folder / "judging"
    if (judging / "key.json").exists():
        raise Refused(f"The packets exist already in {judging}. They are never rebuilt over.")
    last = settled(folder)
    finished = [run_id for run_id, record in last.items() if record["status"] == core.FINISHED]
    chance = random.SystemRandom() if seed is None else random.Random(seed)     # a seed is given only by tests
    chance.shuffle(finished)
    key = {}
    (judging / "packets").mkdir(parents=True, exist_ok=True)
    for judge in core.JUDGES:
        (judging / "answers" / judge).mkdir(parents=True, exist_ok=True)
    for number, run_id in enumerate(finished, start=1):
        subject = core.run_parts(run_id)[0]
        plan = plan_of(folder, run_id, last[run_id])
        position = {slug: n for n, slug in enumerate(plan["order"])}
        concepts = sorted(plan["concepts"], key=lambda c: position.get(c["slug"], len(position)))
        text, numbers = core.build_packet(core.SUBJECTS[subject], concepts, load_gold(subject, gold_dir), chance.randrange(2**32))
        name = f"P{number:02d}"
        (judging / "packets" / f"{name}.txt").write_text(text, encoding="utf-8")
        key[name] = {"run": run_id} | numbers
    write_json(judging / "key.json", key)
    return len(key)


# ---------- score ----------

def read_answers(folder: Path, key: dict) -> dict[str, dict]:
    judged, problems = {}, []
    for name, entry in key.items():
        judged[name] = {}
        for judge in core.JUDGES:
            path = folder / "judging" / "answers" / judge / f"{name}.txt"
            if not path.is_file():
                problems.append(f"{judge}/{name}.txt is missing")
                continue
            try:
                judged[name][judge] = core.parse_answer(path.read_text(encoding="utf-8-sig"), entry)
            except ValueError as error:
                problems.append(f"{judge}/{name}.txt: {error}")
    if problems:
        raise Refused("The judges' replies are not complete:\n" + "\n".join(f"  {p}" for p in problems))
    return judged


def decisions(folder: Path, key: dict, judged: dict, *, gold_dir: Path) -> dict[str, dict]:
    """The person's choice for every disagreement. The first call writes the file to fill in; a filled file is never overwritten."""
    judging = folder / "judging"
    path = judging / "decisions.csv"
    wanted = {(name, g) for name in key for g in core.disagreements(judged[name]["judge-a"], judged[name]["judge-b"])}
    if not wanted:
        return {}
    if not path.exists():
        rows, readable = [], ["Where the two judges differ. In decisions.csv write, per row, an A-number or NONE in 'decision'.", ""]
        for name, gold_number in sorted(wanted, key=lambda w: (w[0], int(w[1][1:]))):
            entry = key[name]
            subject = core.run_parts(entry["run"])[0]
            gold = {g.id: g for g in load_gold(subject, gold_dir)}[entry["gold"][gold_number]]
            text = (judging / "packets" / f"{name}.txt").read_text(encoding="utf-8")
            titles = dict(line[4:].split(". ", 1) for line in text.splitlines() if line.startswith("### A"))
            chosen = {judge: judged[name][judge]["match"][gold_number] or "NONE" for judge in core.JUDGES}
            rows.append({"packet": name, "reference": gold_number, "judge_a": chosen["judge-a"], "judge_b": chosen["judge-b"], "decision": ""})
            readable += [f"{name} {gold_number}: {gold.name} - {gold.description}",
                         *(f"    {judge}: {a} {titles.get(a, '')}".rstrip() for judge, a in chosen.items()), ""]
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        (judging / "disagreements.txt").write_text("\n".join(readable), encoding="utf-8")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if wanted - {(row.get("packet"), row.get("reference")) for row in rows}:
        raise Refused(f"The replies changed after {path.name} was written. Copy your decisions, delete it and run 'score' again.")
    chosen: dict[str, dict] = {}
    for row in rows:
        value = (row.get("decision") or "").strip().upper()
        if value and (value == "NONE" or value in key.get(row["packet"], {}).get("concepts", {})):
            chosen.setdefault(row["packet"], {})[row["reference"]] = None if value == "NONE" else value
    open_ = [w for w in wanted if w[1] not in chosen.get(w[0], {})]
    if open_:
        raise Refused(f"{len(open_)} of {len(wanted)} disagreements are not decided. Read {judging / 'disagreements.txt'} and fill "
                      f"in {path}, then run 'score' again.")
    return chosen


def report(results: dict[str, dict], rule: dict, state: dict) -> str:
    out = ["# Planner comparison", "", f"**The new planner {'PASSED' if rule['passed'] else 'did NOT pass'}.**", "",
           "| Rule | Old | New | Holds |", "|---|---|---|---|"]
    out += [f"| {r['rule']} | {r.get('old', '-')} | {r['new']} | {'yes' if r['passed'] else 'NO'} |" for r in rule["rules"]]
    out += ["", "| Run | Result | Minutes | Sittings | Fell back | Concepts | Core | Full | Off-subject | Repeats | Order violations |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for run_id in core.run_ids():
        r, tries = results[run_id], state["runs"][run_id]["tries"]
        last, fell = tries[-1], sum(t["status"] == core.FELL_BACK for t in tries)
        out.append(f"| {run_id} | {last['status']} | {last['seconds'] / 60:.1f} | {last['sittings']} | {fell} | {r['concepts']} | "
                   f"{r['core_matched']}/{r['core_gold']} | {r['full_matched']}/{r['full_gold']} | "
                   + (f"{r['off_subject']} ({r['off_subject_share']:.0%}) | {r['repeats']} | {r['violations']} |" if r["finished"]
                      else "- | - | - |"))
    for planner in core.PLANNERS:
        tries = [t for run_id, v in state["runs"].items() if core.run_parts(run_id)[1] == planner for t in v["tries"]]
        out += ["", f"{planner} planner: {sum(t['status'] == core.FELL_BACK for t in tries)} tries fell back and were repeated."]
    agreed = sum(r.get("judges_agreed", 0) for r in results.values())
    matched = sum(r["full_gold"] for r in results.values() if r["finished"])
    out += ["", f"The two judges agreed on {agreed} of {matched} matches. Off-subject and repeats count only what both judges flagged.",
            f"Web-search credits used: {state.get('tavily_used', 0)} of {core.TAVILY_CAP}. Transcript credits: 0.", ""]
    return "\n".join(out)


def score(folder: Path, *, gold_dir: Path = GOLD_DIR) -> dict:
    last = settled(folder)
    key = read_json(folder / "judging" / "key.json")
    if key is None:
        raise Refused("Build the packets first.")
    judged = read_answers(folder, key)
    decided = decisions(folder, key, judged, gold_dir=gold_dir)
    name_of = {entry["run"]: name for name, entry in key.items()}
    results = {}
    for run_id, record in last.items():
        gold = load_gold(core.run_parts(run_id)[0], gold_dir)
        if record["status"] != core.FINISHED:
            results[run_id] = {"finished": False, "concepts": 0, "core_matched": 0, "core_gold": sum(g.tier == "core" for g in gold),
                               "full_matched": 0, "full_gold": len(gold), "violations": 0}
            continue
        name = name_of[run_id]
        results[run_id] = {"finished": True} | core.score_plan(plan_of(folder, run_id, record), gold, key[name], judged[name]["judge-a"],
                                                              judged[name]["judge-b"], decided.get(name, {}))
    rule = core.pass_rule(results)
    state = read_json(folder / "state.json")
    write_json(folder / "results.json", {"rule": rule, "runs": results})
    (folder / "results.md").write_text(report(results, rule, state), encoding="utf-8")
    return rule


# ---------- command line ----------

def status_lines(folder: Path) -> list[str]:
    state = read_json(folder / "state.json", {"runs": {}, "tavily_used": 0})
    lines = []
    for run_id in core.run_ids():
        tries = state["runs"].get(run_id, {}).get("tries", [])
        shown = [f"try {t['n']}: {t['status']} {t['reason']} {t['seconds'] / 60:.1f} min".replace("  ", " ") for t in tries]
        lines.append(f"{run_id:12} " + (", ".join(shown) or "not started"))
    return lines + [f"web-search credits used: {state.get('tavily_used', 0)}/{core.TAVILY_CAP}"]


def set_up_log(folder: Path, secrets_to_hide: list[str]) -> None:
    class Redact(logging.Formatter):
        def format(self, record):
            text = super().format(record)
            for secret in secrets_to_hide:
                text = text.replace(secret, "[key]")
            return text

    handler = logging.FileHandler(folder / "run.log", encoding="utf-8")
    handler.setFormatter(Redact("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])          # a web client's INFO lines can show keys in addresses
    logging.getLogger("studygraph").setLevel(logging.INFO)


async def run_command(folder: Path) -> None:
    from app.ingestion.embedder import FastEmbedder
    from app.ingestion.websearch import make_web_search

    key, search_key = read_keys(main_folder_of(ROOT))
    settings = Settings(_env_file=None, database_url=NO_DATABASE, supabase_url=NO_SUPABASE, tavily_api_key=search_key, serper_api_key="")
    embedder = FastEmbedder(cache_dir=ROOT / EMBEDDER_CACHE)
    await embedder.embed(["gear", "chain"])                 # fails here, before any request, if the local model is missing
    set_up_log(folder, [key, search_key])
    await run_next(folder, sites=load_sites(GOLD_DIR), send=gateway._request, settings=settings, embedder=embedder, api_key=key,
                   searcher=lambda ledger: make_web_search(ledger, search_key, settings.serper_api_key), guard=lambda: guard(folder))


def outside_repo(text: str) -> Path:
    folder = Path(text).resolve()
    if any(folder.is_relative_to(repo) for repo in (ROOT, main_folder_of(ROOT))):
        raise Refused("Choose a folder outside the repository: what a run produces is not code.")
    return folder


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compare the old and the new planner under a rule fixed beforehand.")
    parser.add_argument("command", choices=["sites", "freeze", "run", "status", "packets", "score"])
    parser.add_argument("--folder", help="where everything a run produces is kept (outside the repository)")
    args = parser.parse_args(argv)
    if args.command == "sites":
        print("\n".join(sorted(load_sites(GOLD_DIR))))
        return
    if not args.folder:
        parser.error(f"{args.command} needs --folder")
    folder = outside_repo(args.folder)
    if args.command == "freeze":
        record = freeze(folder)
        print(f"Recorded commit {record['commit'][:7]}, {len(record['files'])} files, {record['settings']['blocked_sites']} blocked "
              f"sites in {folder / 'frozen.json'}")
        return
    if args.command == "status":
        print("\n".join(status_lines(folder)))
        return
    check_frozen(folder)
    if args.command == "run":
        asyncio.run(run_command(folder))
    elif args.command == "packets":
        print(f"{packets(folder)} packets written to {folder / 'judging' / 'packets'}")
    else:
        rule = score(folder)
        print(f"The new planner {'PASSED' if rule['passed'] else 'did NOT pass'}. Report: {folder / 'results.md'}")


if __name__ == "__main__":
    main()
