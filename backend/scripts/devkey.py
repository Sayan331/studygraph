
import getpass
from pathlib import Path

ENV_DEV = Path(__file__).resolve().parent.parent / ".env.dev"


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
