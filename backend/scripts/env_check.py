"""
env_check.py - lists every variable NAME that .env.example expects and whether your env file has it: "set", "empty" or "missing". It NEVER prints a value.

Why this file exists: to answer "is my configuration complete?" without opening `.env` (opening it on screen, or in a screenshot, shows every key: that happened
once,). Values are read only to tell empty from set, and are never printed, logged or kept: the output is built from names and three words.
  set      the name is in the file and has a value
  empty    the name is in the file but nothing follows the "="  (fine for optional ones such as ALLOWED_EMAILS or SERPER_API_KEY; not for DATABASE_URL)
  missing  the name is not in the file at all
Names found in your file that .env.example does not know are listed after the table (a typo shows up there).
Run from backend/:   python -m scripts.env_check              (checks .env)
                     python -m scripts.env_check .env.dev     (checks another file in backend/)
It reads files only: it does not load them into the process, and it does not look at the shell's environment variables.
"""
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
NAME_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _has_value(raw: str) -> bool:
    """True if what follows the '=' is a real value. Quotes alone ("" or '') and a trailing '  # comment' do not count as a value."""
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quote = raw[0]
        end = raw.find(quote, 1)
        return end > 1                                   # "" -> empty, "x" -> set
    raw = re.split(r"(?:^|\s+)#", raw, maxsplit=1)[0].strip()      # a '#' at the start, or after a space, begins a comment
    return raw != ""


def read_names(path: Path) -> dict[str, bool]:
    """name -> has a value. Comment lines, blank lines and lines that are not NAME=... are skipped. The value itself is not returned."""
    found: dict[str, bool] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = NAME_LINE.match(line)
        if m:
            found[m.group(1)] = _has_value(m.group(2))
    return found


def check(example: Path, env: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """([(name, 'set' | 'empty' | 'missing')] in .env.example order, [names in env that .env.example does not list])."""
    expected = list(read_names(example))
    actual = read_names(env)
    rows = [(name, "missing" if name not in actual else ("set" if actual[name] else "empty")) for name in expected]
    return rows, [n for n in actual if n not in expected]


def render(rows: list[tuple[str, str]], unknown: list[str], env_name: str) -> str:
    width = max((len(n) for n, _ in rows), default=0)
    lines = [f"{env_name} compared with .env.example (values are never shown):"]
    lines += [f"  {name.ljust(width)}  {status}" for name, status in rows]
    counts = {s: sum(1 for _, x in rows if x == s) for s in ("set", "empty", "missing")}
    lines.append(f"{counts['set']} set, {counts['empty']} empty, {counts['missing']} missing")
    if unknown:
        lines.append("In your file but not in .env.example (typo, or add it to the example): " + ", ".join(unknown))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    env = BACKEND / (argv[0] if argv else ".env")
    example = BACKEND / ".env.example"
    for path in (example, env):
        if not path.is_file():
            print(f"Cannot find {path.name} in backend/.")
            return 1
    rows, unknown = check(example, env)
    print(render(rows, unknown, env.name))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
