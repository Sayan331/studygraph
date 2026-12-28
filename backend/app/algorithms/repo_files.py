"""
repo_files.py - which files of a repository are read, and in what order (pure functions).

Why this file exists:
- A repository can hold tens of thousands of files and we may only look at a few: GitHub allows the whole server 60 requests an hour without a
  token, and a model can only be given so much text. Code chooses; the model never asks for a file.
- Files that hold keys, generated files, installed libraries and anything that is not text are never downloaded.
- The order: what the learner pointed at, the README, a few settings and build files, up to two design documents, then the application's own
  code, then other documents and settings. Tests, scripts, database migrations and generated files come last.
- The code is taken a folder at a time, in turns, so one large folder cannot use up every place. A bigger folder gets more turns.
- "ignore frontend/" in the learner's note removes that folder here, not only in the model's instructions.
"""
import math
import re
from dataclasses import dataclass

SKIP_FOLDERS = {"node_modules", "dist", "build", "out", ".next", "vendor", "target", "__pycache__", ".venv", "venv", "env", "coverage", ".git",
                ".cache", "third_party", "site-packages", "bin", "obj", ".idea", ".vscode", ".gradle", "pods", ".terraform"}
TEXT_ENDINGS = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".cs", ".c", ".h", ".cpp",
                ".hpp", ".cc", ".swift", ".scala", ".sql", ".sh", ".ps1", ".yaml", ".yml", ".toml", ".json", ".ini", ".cfg", ".md", ".rst",
                ".txt", ".html", ".css", ".vue", ".svelte", ".dart", ".r", ".proto", ".graphql", ".tf", ".gradle", ".xml", ".ipynb")
TEXT_NAMES = {"dockerfile", "makefile", "procfile", "jenkinsfile", "readme", "license"}
LOCK_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock", "requirements.lock", "go.sum", "gemfile.lock",
              "composer.lock", "uv.lock"}
MANIFESTS = {"package.json", "pyproject.toml", "setup.py", "go.mod", "cargo.toml", "pom.xml", "build.gradle", "dockerfile", "compose.yaml",
             "compose.yml", "docker-compose.yml", "docker-compose.yaml", "makefile", "procfile", "environment.yml"}
ENTRY_NAMES = {"main", "app", "server", "index", "manage", "cli", "__main__", "run", "train", "pipeline"}
_SECRET_FILE = re.compile(r"(?i)^(?:\.env.*|.*\.(?:pem|key|p12|pfx|keystore|jks|tfvars|tfstate|kdbx)|id_(?:rsa|dsa|ecdsa|ed25519).*"
                          r"|(?:credentials|secrets?|service[-_]?account)[-_\w.]*\.(?:json|ya?ml|toml|ini|txt)|\.(?:npmrc|pypirc|netrc|htpasswd)"
                          r"|kubeconfig)$")
_TEST = re.compile(r"(?i)(?:^|/)(?:tests?|__tests__|specs?|e2e|fixtures|__mocks__|testdata|cypress)/|(?:^|/)(?:test_[^/]+|conftest\.py)$"
                   r"|[._-](?:test|spec)\.[a-z]+$|_test\.go$")
_GENERATED = re.compile(r"(?i)(?:^|/)(?:generated|__generated__|gen)/|\.generated\.|\.g\.dart$|_pb2(?:_grpc)?\.py$|\.pb\.go$|\.d\.ts$")
_MIGRATION = re.compile(r"(?i)(?:^|/)(?:migrations?|alembic|seeds?)/")
_SCRIPT = re.compile(r"(?i)(?:^|/)(?:scripts?|tools|examples?|samples?|demos?|benchmarks?|deploy|deployment|infra|ci|\.github)/"
                     r"|\.(?:sh|ps1)$")
CODE_ENDINGS = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".cs", ".c", ".h", ".cpp",
                ".hpp", ".cc", ".swift", ".scala", ".sql", ".vue", ".svelte", ".dart", ".r", ".proto", ".graphql", ".ipynb")
_IGNORE = re.compile(r"(?i)\b(?:ignore|skip|exclude|not)\b([^.;\n]*)")
_PATHLIKE = re.compile(r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]*)+|[A-Za-z0-9_\-]+\.[A-Za-z]{1,6}")


@dataclass(frozen=True)
class TreeFile:
    path: str
    sha: str
    size: int


def readable(path: str, size: int, max_bytes: int) -> bool:
    """True if this file may be downloaded at all."""
    parts = path.split("/")
    name = parts[-1].lower()
    if any(part.lower() in SKIP_FOLDERS for part in parts[:-1]) or _SECRET_FILE.match(name) or name in LOCK_FILES:
        return False
    if ".min." in name or not (name.endswith(TEXT_ENDINGS) or name in TEXT_NAMES):
        return False
    return 0 < size <= max_bytes


def has_tests(paths: list[str]) -> bool:
    return any(_TEST.search(p) for p in paths)


def focus_of(note: str) -> tuple[list[str], list[str]]:
    """(paths the learner points at, paths they ask us to ignore), from their free-text note."""
    ignored: list[str] = []
    rest = note
    for match in _IGNORE.finditer(note):
        found = _PATHLIKE.findall(match.group(1))
        ignored += [p.strip("/.").lower() for p in found if p.strip("/.")]
        if found:
            rest = rest.replace(match.group(), " ")
    wanted = [p.strip("/.").lower() for p in _PATHLIKE.findall(rest) if p.strip("/.")]
    return wanted, ignored


def _under(path: str, wanted: str) -> bool:
    return path == wanted or path.startswith(wanted + "/") or path.endswith("/" + wanted) or f"/{wanted}/" in path


def _kind(path: str) -> str:
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    stem = name.split(".")[0]
    if _TEST.search(low):
        return "test"
    if _GENERATED.search(low):
        return "generated"
    if _MIGRATION.search(low):
        return "migration"
    if stem == "readme" and "/" not in low:
        return "readme"
    if name in MANIFESTS or (name.startswith("requirements") and name.endswith(".txt")):
        return "manifest"
    if name.endswith((".md", ".rst")) or name.endswith(".txt"):
        return "design" if _DESIGN.search(low) else "doc"
    if _SCRIPT.search(low):
        return "script"
    return "code" if low.endswith(CODE_ENDINGS) else "other"


ORDER = ("focus", "readme", "manifest", "design", "code", "doc", "other", "test", "script", "migration", "generated")
MOST = {"readme": 1, "manifest": 4, "design": 2, "doc": 8, "test": 5}
ENTRIES_FIRST = 5
_DESIGN = re.compile(r"(?i)design|architecture|decision|\badr\b|\bnotes\b")
_DOC_LAST = re.compile(r"(?i)licen[sc]e|code_of_conduct|contributing|changelog|security\.md")


def _spread(files: list[TreeFile], most: int) -> list[TreeFile]:
    """The first `most` of the application's code, in the order it is read: entry points near the top, then folders take turns, a bigger
    folder more often (but not in proportion, or one folder of long files would take every place), its longest file first."""
    entries = sorted((f for f in files if f.path.count("/") <= 2 and f.path.lower().rsplit("/", 1)[-1].split(".")[0] in ENTRY_NAMES),
                     key=lambda f: (f.path.count("/"), -f.size, f.path))[:ENTRIES_FIRST]
    first = {f.path for f in entries}
    files = [f for f in files if f.path not in first]
    folders: dict[str, list[TreeFile]] = {}
    for f in files:
        folders.setdefault(f.path.rpartition("/")[0], []).append(f)
    for members in folders.values():
        members.sort(key=lambda f: (-f.size, f.path))
    weight = {folder: math.sqrt(sum(f.size for f in members)) for folder, members in folders.items()}
    taken = dict.fromkeys(folders, 0)
    out: list[TreeFile] = list(entries)
    while len(out) < min(most, len(files) + len(entries)):
        folder = max((n for n in folders if taken[n] < len(folders[n])), key=lambda n: (weight[n] / (taken[n] + 1), -n.count("/"), n))
        out.append(folders[folder][taken[folder]])
        taken[folder] += 1
    return out


def pick(files: list[TreeFile], note: str, *, max_files: int, max_bytes: int) -> list[TreeFile]:
    """The files to read, in the order they matter."""
    wanted, ignored = focus_of(note)
    kinds: dict[str, list[TreeFile]] = {kind: [] for kind in ORDER}
    for f in files:
        low = f.path.lower()
        if not readable(f.path, f.size, max_bytes) or any(_under(low, i) for i in ignored) or _DOC_LAST.search(low.rsplit("/", 1)[-1]):
            continue
        kinds["focus" if any(_under(low, w) for w in wanted) else _kind(f.path)].append(f)
    for kind, members in kinds.items():
        members.sort(key=lambda f: (f.path.count("/"), f.path.lower()))
    # inside what the learner pointed at, too: their code before its tests, long files first
    kinds["focus"].sort(key=lambda f: (_kind(f.path) in ("test", "script", "migration", "generated"), -f.size, f.path.lower()))
    kinds["code"] = _spread(kinds["code"], max_files)
    chosen: list[TreeFile] = []
    for kind in ORDER:
        chosen += kinds[kind][:MOST.get(kind, max_files)]
    return chosen[:max_files]
