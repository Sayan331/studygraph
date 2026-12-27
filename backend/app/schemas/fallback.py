"""
fallback.py - what a gap concept gets when no good video segment exists.

Why this file exists:
- Fallback order for a gap: cached library -> channel fallback -> web articles -> YouTube search + transcript -> a clearly labelled note.
  The first two and the fourth produce ordinary video `Segment`s. The other two produce a `FallbackItem`:
  * kind "article": a link, the section to open and OUR OWN short summary. Never the page's text.
  * kind "note": a few sentences written by StudyGraph's model, always shown as "written by StudyGraph", never as a source.
- `ArticlePicks` / `NoteDraft` are the strict shapes the gap-filler LLM must answer in; code validates them.
"""
from typing import Literal

from pydantic import BaseModel, Field


class FallbackItem(BaseModel):
    kind: Literal["article", "note"]
    title: str = ""                       # article: the page title; note: the fixed label "Written by StudyGraph"
    url: str = ""                         # article only
    domain: str = ""                      # article only: the site (e.g. "medium.com"), shown separately from the title
    section: str = ""                     # article: which part to read, from the snippet and title (may be empty)
    summary: str = ""                     # article: our own 1-2 sentences; note: the note itself
    source: Literal["web_search", "studygraph", "prepared", "chat"] = "web_search"       # prepared: from a subject core; chat: the learner's own chat


class ArticlePick(BaseModel):
    ref: str = Field(description="The result's ref: r1, r2, ...")
    relevance: int = Field(ge=0, le=3, description="0 = unrelated, 3 = teaches this concept well")
    summary: str = Field(max_length=600, description="Our own one or two sentences about what the page teaches for this concept")
    section: str = Field(default="", max_length=300, description="Which part of the page to read, only if the title or snippet shows it")


class ArticlePicks(BaseModel):
    picks: list[ArticlePick]


class NoteDraft(BaseModel):
    text: str = Field(max_length=4000, description="A short explanation of the concept for an interview candidate")
