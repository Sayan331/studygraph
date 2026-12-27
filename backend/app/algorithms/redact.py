"""
redact.py - takes secrets and contact details out of a project's text before a model or the database sees it (pure functions).

Why this file exists:
- A public repository often holds something that should not be public: a key left in a settings file, a password in a connection string, an email
  in a header. We must not copy it into a request to a model or into our database.
- Both cleaners work line by line and never add or remove a line, so line numbers still point at the right place in the original file.
- A secret is reported as a line number only, never as its value.
- A scan like this can miss an unusual secret, so the screen never claims a repository is clean.
"""
import math
import re

SECRET_MARK = "[secret removed]"
EMAIL_MARK = "[email removed]"
PHONE_MARK = "[phone removed]"
LINK_MARK = "[link removed]"
ADDRESS_MARK = "[address removed]"

# Keys that are recognisable by their shape alone.
_SHAPES = [re.compile(p) for p in (
    r"(?:AKIA|ASIA)[0-9A-Z]{16}",                                       # AWS access key id
    r"gh[pousr]_[A-Za-z0-9]{30,}", r"github_pat_[A-Za-z0-9_]{22,}",     # GitHub
    r"AIza[0-9A-Za-z_\-]{35}",                                          # Google
    r"(?<![A-Za-z0-9])sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}",           # OpenAI, Anthropic
    r"(?:sk|rk)_live_[A-Za-z0-9]{16,}",                                 # Stripe
    r"xox[abprs]-[A-Za-z0-9\-]{10,}",                                   # Slack
    r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}",                    # SendGrid
    r"(?<![A-Za-z0-9])(?:hf|gsk|tvly|sb_secret)_[A-Za-z0-9_\-]{20,}",   # Hugging Face, Groq, Tavily, Supabase
    r"tvly-[A-Za-z0-9_\-]{20,}",
    r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",  # a signed login token
)]
_KEY_BLOCK_START = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")
_KEY_BLOCK_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY")
_URL_PASSWORD = re.compile(r"(?P<head>[a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@'\"]*:)(?P<value>[^/\s@'\"]{3,})(?=@)")
_SECRET_NAME = r"(?:password|passwd|pwd|secret|token|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|client[_\-]?secret|auth[_\-]?key|credential)"
_QUOTED = re.compile(rf"(?i)(?P<head>[\w.\-]*{_SECRET_NAME}[\w.\-]*[\"']?\s*(?:=|:|=>)\s*)(?P<q>[\"'])(?P<value>[^\"'\s]{{6,}})(?P=q)")
_UNQUOTED = re.compile(r"^(?P<head>\s*(?:export\s+|-\s+)?[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|API_?KEY|ACCESS_KEY|PRIVATE_KEY)[A-Z0-9_]*\s*[=:]\s*)"
                       r"(?P<value>[^\s#'\"(){}\[\]]{8,})(?=\s*(?:#.*)?$)")
_RANDOM = re.compile(r"[A-Za-z0-9+/_=\-]{32,}")
_PLACEHOLDER = re.compile(r"(?i)^(?:\$|<|\{|%|\.\.\.)|your[_\-]|xxx|change[_\-]?me|replace|placeholder|example|\*\*\*|process\.env|os\.environ|getenv|\[secret")


def _placeholder(value: str) -> bool:
    """An obvious stand-in (`<your-key>`, `changeme`, `${TOKEN}`), or a plain word such as "bearer": not worth reporting."""
    plain_word = value.isalpha() and len(value) < 12
    return bool(_PLACEHOLDER.search(value)) or plain_word or len(set(value)) <= 2


def _entropy(value: str) -> float:
    return -sum(p * math.log2(p) for p in (value.count(c) / len(value) for c in set(value)))


def _looks_random(value: str) -> bool:
    """A long mix of small and capital letters and digits that reads like no word or path."""
    return (value.count("/") < 3 and any(c.isupper() for c in value) and any(c.islower() for c in value)
            and sum(c.isdigit() for c in value) >= 3 and _entropy(value) >= 4.2)


def redact_secrets(text: str) -> tuple[str, list[int]]:
    """(the text with secrets replaced, the line numbers where something was replaced)."""
    out: list[str] = []
    hits: list[int] = []
    in_key = False
    for number, line in enumerate(text.split("\n"), start=1):
        if in_key or _KEY_BLOCK_START.search(line):
            in_key = not _KEY_BLOCK_END.search(line)
            out.append(SECRET_MARK)
            hits.append(number)
            continue
        cleaned = line
        for shape in _SHAPES:
            cleaned = shape.sub(SECRET_MARK, cleaned)
        for pattern in (_URL_PASSWORD, _QUOTED, _UNQUOTED):
            cleaned = pattern.sub(_replace_value, cleaned)
        cleaned = _RANDOM.sub(lambda m: SECRET_MARK if _looks_random(m.group()) else m.group(), cleaned)
        if cleaned != line:
            hits.append(number)
        out.append(cleaned)
    return "\n".join(out), hits


def _replace_value(match: re.Match) -> str:
    if _placeholder(match.group("value")):
        return match.group()
    whole, start = match.group(), match.start()
    return whole[: match.start("value") - start] + SECRET_MARK + whole[match.end("value") - start:]


# ---------------------------------------------------------------- text a reader cannot see

# Zero-width and direction-changing characters, and the "tag" characters: all invisible on screen, and a way to hide words from the person.
_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)


def strip_hidden(text: str, *, markdown: bool) -> str:
    """Without invisible characters and, in a Markdown file, without HTML comments (GitHub does not show them). Line breaks stay."""
    text = _INVISIBLE.sub("", text)
    return _COMMENT.sub(lambda m: "\n" * m.group().count("\n"), text) if markdown else text


# ---------------------------------------------------------------- contact details

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_PHONES = [re.compile(p) for p in (
    r"(?<![\w.])\+\d{1,3}[ .\-]?(?:\(?\d{2,5}\)?[ .\-]?){1,4}\d{2,5}(?!\w)",       # +91 98765 43210
    r"(?<![\w.\-])\(?\d{3}\)?[ .\-]\d{3}[ .\-]\d{4}(?![\w.\-])",                   # 555-123-4567
    r"(?<![\w.\-])[6-9]\d{4}[ \-]?\d{5}(?![\w.\-])",                               # an Indian mobile number
)]
_ANY_LINK = re.compile(r"(?i)(?:https?://|www\.)[^\s)\]>\"']+|(?<![\w.])(?:linkedin\.com|github\.com)/[^\s)\]>\"']+")
_PROFILE_LINK = re.compile(r"(?i)(?:https?://)?(?:www\.)?(?:linkedin\.com/in/[^\s)\]>\"']+|(?:twitter|x|instagram|facebook)\.com/[A-Za-z0-9_.]+"
                           r"|(?:t\.me|wa\.me)/[^\s)\]>\"']+|github\.com/[A-Za-z0-9\-]+(?![A-Za-z0-9\-]|/[A-Za-z0-9_.\-]))")
_ADDRESS = re.compile(r"(?i)^\s*(?:postal |home )?address\s*[:\-]|(?=.*\b(?:road|street|nagar|lane|sector|flat|house|apartment|colony|pin ?code|pin)\b)"
                      r".*\b\d{3} ?\d{3}\b")


def redact_contacts(text: str, *, own_words: bool) -> str:
    """Emails and phone numbers are removed from every text. From what a person typed (`own_words`) also every link and address line; from a
    repository file only links to a person's profile, because a link to a library or an API is part of the code."""
    cleaned = _EMAIL.sub(EMAIL_MARK, text)
    for phone in _PHONES:
        cleaned = phone.sub(PHONE_MARK, cleaned)
    if not own_words:
        return _PROFILE_LINK.sub(LINK_MARK, cleaned)
    cleaned = _ANY_LINK.sub(LINK_MARK, cleaned)
    return "\n".join(ADDRESS_MARK if _ADDRESS.search(line) else line for line in cleaned.split("\n"))


def clean_own_words(text: str) -> str:
    """What a learner typed, with secrets and contact details gone."""
    return redact_contacts(redact_secrets(text)[0], own_words=True).strip()
