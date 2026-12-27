"""
github.py - reads a PUBLIC repository through GitHub's API, without any token.

Why this file exists:
- Learners name their own projects; we read a small part of them. Only `api.github.com` is ever contacted, and only with an owner and a
  repository name that passed a strict check, so a learner cannot make our server fetch some other address.
- Nothing is cloned or run. Every answer has a size limit, every request a time limit, and a redirect is followed only if it stays on GitHub's API.
- Without a token GitHub allows about 60 requests an hour for the whole server, so "limit reached" is an ordinary answer with its own message.
- A deleted repository and a private one look the same from outside (404), so the message says both.
"""
import base64
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.algorithms.repo_files import TreeFile

API = "https://api.github.com"
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9\-]{0,38})$")
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
_URL = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([^/\s?#]+)/([^/\s?#]+?)(?:\.git)?/?(?:[/?#].*)?$", re.IGNORECASE)
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "StudyGraph (+https://studygraph.sayansadhukhan.dev)",
           "X-GitHub-Api-Version": "2022-11-28"}
MAX_ANSWER_BYTES = 8_000_000          # GitHub cuts a file list at about 7 MB; a bigger answer is not something we asked for
TIMEOUT_SECONDS = 20.0

NOT_A_REPO = 'That is not a GitHub repository. Paste its address, like https://github.com/name/project, or write "name/project".'
NOT_FOUND = "We could not find a public repository with that name. It may be private, deleted or misspelt."


class GitHubError(Exception):
    """`kind`: bad_name, not_found, private, rate_limit, empty, too_big, unavailable. The message is safe to show."""

    def __init__(self, kind: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


def parse_repo(text: str) -> tuple[str, str]:
    """(owner, name) from a pasted address or "owner/name". Raises GitHubError for anything else, other websites included."""
    value = text.strip()
    match = _URL.match(value)
    parts = list(match.groups()) if match else value.removesuffix(".git").split("/")
    if len(parts) != 2 or not _OWNER.match(parts[0]) or not _NAME.match(parts[1]) or parts[1] in (".", ".."):
        raise GitHubError("bad_name", NOT_A_REPO)
    return parts[0], parts[1]


def valid_user(name: str) -> str:
    value = name.strip().removeprefix("@")
    if not _OWNER.match(value):
        raise GitHubError("bad_name", "That is not a GitHub user name.")
    return value


def line_url(owner: str, name: str, sha: str, path: str, start: int, end: int) -> str:
    """A permanent link to lines of a file at the commit that was read. Built here, never taken from a model or a file."""
    plain = "?plain=1" if path.lower().endswith((".md", ".rst", ".ipynb")) else ""      # otherwise GitHub renders the page and the lines are lost
    return f"https://github.com/{owner}/{name}/blob/{sha}/{quote(path)}{plain}#L{start}-L{end}"


@dataclass(frozen=True)
class RepoSummary:
    name: str
    full_name: str
    description: str
    language: str
    fork: bool
    pushed_at: str


class GitHubClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, clock=time.time) -> None:
        self._client = httpx.AsyncClient(transport=transport, headers=HEADERS, timeout=TIMEOUT_SECONDS, follow_redirects=False)
        self._clock = clock
        self.requests = 0
        self.remaining: int | None = None      # requests left this hour, as GitHub last said
        self.reset_at: float | None = None

    async def close(self) -> None:
        await self._client.aclose()

    def wait_message(self) -> str:
        minutes = max(1, round(((self.reset_at or self._clock() + 3600) - self._clock()) / 60))
        return f"GitHub's hourly request limit for this server is used up. Try again in about {minutes} minute{'s' if minutes != 1 else ''}."

    def _limited(self, retry_after: int | None = None) -> GitHubError:
        return GitHubError("rate_limit", self.wait_message(), retry_after)

    async def _get(self, url: str, *, redirected: bool = False) -> object:
        self.requests += 1
        try:
            async with self._client.stream("GET", url) as response:
                body = bytearray()
                async for part in response.aiter_bytes():
                    body += part
                    if len(body) > MAX_ANSWER_BYTES:
                        raise GitHubError("too_big", "This repository's file list is too large to read.")
        except httpx.HTTPError:
            raise GitHubError("unavailable", "GitHub did not answer. Please try again in a few minutes.") from None
        headers = response.headers
        if headers.get("x-ratelimit-remaining", "").isdigit():
            self.remaining = int(headers["x-ratelimit-remaining"])
        if headers.get("x-ratelimit-reset", "").isdigit():
            self.reset_at = float(headers["x-ratelimit-reset"])
        status = response.status_code
        if status in (301, 302, 307) and not redirected:
            target = headers.get("location", "")
            if target.startswith(API + "/"):                # a renamed repository; never anywhere but GitHub's API
                return await self._get(target, redirected=True)
            raise GitHubError("unavailable", "GitHub sent us somewhere else. Paste the repository's current address.")
        if status == 429 or (status == 403 and (self.remaining == 0 or "retry-after" in headers)):
            raise self._limited(int(headers["retry-after"]) if headers.get("retry-after", "").isdigit() else None)
        if status == 404:
            raise GitHubError("not_found", NOT_FOUND)
        if status == 409:
            raise GitHubError("empty", "This repository has no files yet.")
        if status != 200:
            raise GitHubError("unavailable", f"GitHub could not give us this repository (status {status}).")
        try:
            return json.loads(bytes(body))
        except ValueError:
            raise GitHubError("unavailable", "GitHub's answer could not be read.") from None

    async def list_repos(self, user: str) -> list[RepoSummary]:
        data = await self._get(f"{API}/users/{valid_user(user)}/repos?type=owner&sort=pushed&per_page=100")
        return [RepoSummary(name=r["name"], full_name=r["full_name"], description=(r.get("description") or "")[:200],
                            language=r.get("language") or "", fork=bool(r.get("fork")), pushed_at=r.get("pushed_at") or "")
                for r in data if not r.get("private")]

    async def head(self, owner: str, name: str) -> str:
        """The commit that is newest on the default branch. A private repository is refused even if GitHub would show it."""
        info = await self._get(f"{API}/repos/{owner}/{name}")
        if info.get("private"):
            raise GitHubError("private", "Only public repositories are read.")
        branch = quote(info.get("default_branch") or "main", safe="")
        return str((await self._get(f"{API}/repos/{owner}/{name}/commits/{branch}"))["sha"])

    async def tree(self, owner: str, name: str, sha: str) -> list[TreeFile]:
        """Every file at this commit. A list GitHub had to cut is refused: we would not know what is missing."""
        data = await self._get(f"{API}/repos/{owner}/{name}/git/trees/{sha}?recursive=1")
        if data.get("truncated"):
            raise GitHubError("too_big", "This repository has too many files: GitHub cut its file list short, so it cannot be read reliably.")
        return [TreeFile(path=e["path"], sha=e["sha"], size=int(e.get("size") or 0))
                for e in data.get("tree", []) if e.get("type") == "blob" and e.get("mode") != "120000"]     # 120000 = a symbolic link

    async def blob(self, owner: str, name: str, sha: str) -> str | None:
        """One file's text, or None if it is not text."""
        data = await self._get(f"{API}/repos/{owner}/{name}/git/blobs/{sha}")
        try:
            raw = base64.b64decode(data.get("content", ""))
        except ValueError:
            return None
        return None if b"\x00" in raw else raw.decode("utf-8", errors="replace")

    def check_room(self, needed: int) -> None:
        """Stop before downloading half a repository that the hour's limit cannot finish."""
        if self.remaining is not None and self.remaining < needed:
            raise self._limited()
