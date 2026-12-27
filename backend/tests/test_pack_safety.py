"""
test_pack_safety.py - nothing a learner uploads can become public or a prepared subject for others.

Why this file exists: two things make a roadmap's content readable by other people: the public flag (`roadmaps.is_sample`) and a published subject
core. Neither may be reachable from a route or a background job, and the one statement that sets the flag refuses every roadmap that was not
imported from a file. These checks read the app's own source, so a route added later is covered too.
"""
import asyncio
import re
from pathlib import Path

import pytest

from app.db import curated_repo

APP = Path(__file__).resolve().parents[1] / "app"


def sources() -> dict[str, str]:
    return {p.relative_to(APP).as_posix(): p.read_text(encoding="utf-8") for p in APP.rglob("*.py")}


def test_only_one_statement_can_make_a_roadmap_public_and_only_for_an_imported_one():
    writes = {name: found for name, text in sources().items() if (found := re.findall(r"set\s+is_sample\s*=[^\"\n]*", text))}
    assert list(writes) == ["db/curated_repo.py"] and len(writes["db/curated_repo.py"]) == 1
    assert "origin = 'curated'" in writes["db/curated_repo.py"][0]


def test_no_route_or_job_can_publish_anything():
    inside = {name: text for name, text in sources().items() if name.startswith(("api/", "pipeline/", "agents/", "main"))}
    assert len(inside) > 20
    for name, text in inside.items():
        assert not re.search(r"set_public|core_repo\.(publish|withdraw)|curated_repo\.|insert into field_maps\b", text), name


def test_an_uploaded_roadmap_is_refused_the_public_flag():
    class NoRow:
        rowcount = 0                    # what the database answers: the statement only matches imported roadmaps

    class Session:
        async def execute(self, *_a, **_k):
            return NoRow()

    with pytest.raises(curated_repo.ImportRefused):
        asyncio.run(curated_repo.set_public(Session(), "a pack roadmap", True))
