"""
fakes_cores.py - two small made-up subject cores, for the tests and for scripts/smoke_cores_db.py.

Why this file exists: both need cores that are small, complete and obviously not real. "Alpha" has a topic with a video, one with an article and
one with nothing; "Beta" teaches one of Alpha's topics again, so copying both shows what overlap does.
"""
VIDEO = "zzzzzzzzzz1"


def concept(cid: str, module: str, title: str, *, priority: str = "good", video: bool = False, article: bool = False, **more) -> dict:
    resources = []
    if video:
        resources.append({"type": "video", "youtube_id": VIDEO, "title": "A made-up video", "channel": "Nobody", "role": "primary",
                          "start_s": 10, "end_s": 70, "summary": "Says something."})
    if article:
        resources.append({"type": "article", "url": "https://example.org/page", "title": "A made-up page", "summary": "Says something."})
    return {"id": cid, "module": module, "title": title, "level": "core", "description": f"What {title} is.",
            "why_it_matters": "It comes up.", "relates_to": "It stands alone.", "priority": priority,
            "questions": [{"question": f"What is {title}?"}], "resources": resources, **more}


def _core(subject: str, title: str, modules: list[tuple[str, str]], concepts: list[dict], **more) -> dict:
    used = any(r["type"] == "video" for c in concepts for r in c["resources"])
    return {"format": "studygraph-core-v1", "subject": subject, "title": title, "accepted_names": [title], "covers": "Made-up things.",
            "not_covered": "Everything else.", "stability": "stable",
            "origin": {"kind": "curated_file", "record": "Made up for a test.", "made_on": "2026-12-27"}, "outcome": "You know made-up things.",
            "modules": [{"id": i, "title": t} for i, t in modules], "concepts": concepts,
            "videos": {VIDEO: {"title": "A made-up video", "channel": "Nobody", "duration_s": 600}} if used else {}, **more}


def alpha() -> dict:
    return _core("ztest-alpha", "Zeta Alpha", [("first", "First"), ("second", "Second")], [
        concept("one", "first", "Quorble", priority="must", video=True, note="A note on it.", why_next="Start here."),
        concept("two", "first", "Flimmet", article=True, prerequisites=["one"], helps_first=["Binary trees"]),
        concept("three", "second", "Grellow", prerequisites=["two"], related=[{"concept": "one", "kind": "uses"}]),
    ])


def beta() -> dict:
    return _core("ztest-beta", "Zeta Beta", [("main", "Main")], [
        concept("again", "main", "Quorble seen again", video=True),
        concept("next", "main", "Plonk", priority="must", video=True, prerequisites=["again"], helps_first=["Flimmet"]),
        concept("last", "main", "Sprock", article=True, prerequisites=["next"]),
    ], same_as=[{"subject": "ztest-alpha", "topic": "again", "their_topic": "one"}])
