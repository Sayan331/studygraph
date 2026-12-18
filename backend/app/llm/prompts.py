"""
prompts.py - loads agent prompts from config/prompts/*.md and fills in placeholders.

Why this file exists:
- Prompts live in their own Markdown files so they can be read, reviewed and improved
  like documents, without touching Python code.
- Placeholders are written {{name}}. We use our own simple replacement instead of Python's
  str.format, because prompts contain JSON examples full of { } that str.format would break on.
"""
from functools import lru_cache
from pathlib import Path

# backend/app/llm/prompts.py -> parents[2] is backend/
PROMPTS_DIR = Path(__file__).resolve().parents[2] / "config" / "prompts"


@lru_cache
def load_prompt(name: str) -> str:
    """Read config/prompts/<name>.md once and keep it in memory."""
    path = PROMPTS_DIR / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def render(name: str, **values: str) -> str:
    """Load a prompt and replace each {{key}} with its value."""
    text = load_prompt(name)
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text