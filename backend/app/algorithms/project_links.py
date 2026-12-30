"""Build source links for project findings."""
from app.ingestion import github
from app.schemas.projects import Link, Passage


def link(kind: str, repo_url: str | None, commit: str | None, passage: Passage) -> Link:
    if kind == "description" or not repo_url or not commit:
        return Link(text=f"From your answer: {passage.file}")
    owner, name = github.parse_repo(repo_url)
    url = github.line_url(owner, name, commit, passage.file, passage.start, passage.end)
    if passage.file.lower().endswith(".ipynb"):          # our line numbers count the notebook's code, not the file's lines
        return Link(text=passage.file, url=url.split("?")[0])
    lines = f"line {passage.start}" if passage.start == passage.end else f"lines {passage.start} to {passage.end}"
    return Link(text=f"{passage.file}, {lines}", url=url)
