"""Data models for fallback."""
from typing import Literal

from pydantic import BaseModel, Field


class FallbackItem(BaseModel):
    kind: Literal["article", "note"]
    title: str = ""
    url: str = ""
    domain: str = ""
    section: str = ""
    summary: str = ""
    source: Literal["web_search", "studygraph", "prepared", "chat"] = "web_search"


class ArticlePick(BaseModel):
    ref: str = Field(description="The result's ref: r1, r2, ...")
    relevance: int = Field(ge=0, le=3, description="0 = unrelated, 3 = teaches this concept well")
    summary: str = Field(max_length=600, description="Our own one or two sentences about what the page teaches for this concept")
    section: str = Field(default="", max_length=300, description="Which part of the page to read, only if the title or snippet shows it")


class ArticlePicks(BaseModel):
    picks: list[ArticlePick]


class NoteDraft(BaseModel):
    text: str = Field(max_length=4000, description="A short explanation of the concept for an interview candidate")
