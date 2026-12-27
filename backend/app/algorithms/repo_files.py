"""
repo_files.py - which files of a repository are read, and in what order (pure functions).

Why this file exists:
- A repository can hold tens of thousands of files and we may only look at a few: GitHub allows the whole server 60 requests an hour without a
  token, and a model can only be given so much text. Code chooses; the model never asks for a file.
- Files that hold keys, generated files, installed libraries and anything that is not text are never downloaded.
- The order: what the learner pointed at, the README, design documents, settings and build files, entry points, a few tests, then other code.
- "ignore frontend/" in the learner's note removes that folder here, not only in the model's instructions.
"""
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
_TEST = re.compile(r"(?i)(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_[^/]+$|[._-](?:test|spec)\.[a-z]+$|_test\.go$")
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
    name, depth = low.rsplit("/", 1)[-1], low.count("/")
    stem = name.split(".")[0]
    if _TEST.search(low):
        return "test"
    if stem == "readme" and depth == 0:
        return "readme"
    if name.endswith((".md", ".rst")) or (name.endswith(".txt") and not name.startswith("requirements")):
        return "doc"
    if name in MANIFESTS or (name.startswith("requirements") and name.endswith(".txt")) or low.startswith(".github/workflows/"):
        return "manifest"
    if stem in ENTRY_NAMES and depth <= 3:
        return "entry"
    return "other"


ORDER = ("focus", "readme", "doc", "manifest", "entry", "test", "other")
MOST = {"readme": 1, "doc": 10, "manifest": 6, "test": 5}
_DOC_FIRST = re.compile(r"(?i)design|architecture|decision|adr|bug|readme|notes|why|report")
_DOC_LAST = re.compile(r"(?i)licen[sc]e|code_of_conduct|contributing|changelog|security\.md")


def pick(files: list[TreeFile], note: str, *, max_files: int, max_bytes: int) -> list[TreeFile]:
    """The files to read, in the order they matter."""
    wanted, ignored = focus_of(note)
    ranked: list[tuple[tuple, str, TreeFile]] = []
    for f in files:
        low = f.path.lower()
        if not readable(f.path, f.size, max_bytes) or any(_under(low, i) for i in ignored) or _DOC_LAST.search(low.rsplit("/", 1)[-1]):
            continue
        kind = "focus" if any(_under(low, w) for w in wanted) else _kind(f.path)
        favoured = 0 if kind == "doc" and _DOC_FIRST.search(low) else 1
        data_like = 1 if low.endswith((".json", ".xml", ".css", ".html", ".txt", ".ini", ".cfg")) and kind == "other" else 0
        key = (ORDER.index(kind), favoured, data_like, low.count("/"), -f.size if kind in ("other", "focus") else 0, low)
        ranked.append((key, kind, f))
    ranked.sort(key=lambda item: item[0])

    chosen: list[TreeFile] = []
    used: dict[str, int] = {}
    for _, kind, f in ranked:
        if used.get(kind, 0) >= MOST.get(kind, max_files):
            continue
        used[kind] = used.get(kind, 0) + 1
        chosen.append(f)
        if len(chosen) == max_files:
            break
    return chosen
