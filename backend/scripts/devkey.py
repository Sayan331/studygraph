"""
devkey.py - shared helper for the try-scripts: get the maintainer's dev LLM key without retyping it.

Why this file exists:
- Every try-script used to ask for the key with a hidden prompt, which is tedious while testing.
- The maintainer's own dev key lives in backend/.env.dev (gitignored, never read by the server), as
  GEMINI_API_KEY=... and/or ANTHROPIC_API_KEY=....
- If the file or the line is missing or empty, we fall back to the hidden prompt.
The key is never printed; we only say where it came from.
"""
import getpass
from pathlib import Path

ENV_DEV = Path(__file__).resolve().parent.parent / ".env.dev"   # backend/.env.dev


def _read_env_dev(path: Path = ENV_DEV) -> dict[str, str]:
    """Parse simple KEY=VALUE lines. Ignores blanks and # comments; strips optional quotes."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("'\"")
    return values


def get_key(provider: str) -> str:
    """Return the dev key for `provider` ("gemini" / "anthropic"), else ask with a hidden prompt."""
    var = f"{provider.upper()}_API_KEY"
    key = _read_env_dev().get(var, "")
    if key:
        print(f"Using {var} from backend/.env.dev")
        return key
    return getpass.getpass(f"{provider} key (hidden as you paste; or put {var}= in backend/.env.dev): ").strip()
