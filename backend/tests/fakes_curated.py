def video_id(n: int) -> str:
    return f"vid{n:08d}"


def concept(n: int, module: str, **extra) -> dict:
    return {"id": f"c{n}", "module": module, "title": f"Concept {n}", "level": "core", "description": f"What {n} is.",
            "why_it_matters": "Why.", "relates_to": "How.",
            "resources": [{"type": "video", "youtube_id": video_id(n), "title": f"Video {n}", "channel": "Made-up channel", "role": "primary",
                           "start_s": 60, "end_s": 600, "summary": "Teaches it."}], **extra}


def roadmap(modules: int = 2, per_module: int = 2, *, stage: str = "one", first: int = 1, partial: bool = False,
            title: str = "Made-up roadmap") -> dict:
    mods, concepts, n = [], [], first
    for m in range(modules):
        mid = f"{stage}-m{m + 1}"
        mods.append({"id": mid, "title": f"Module {mid}", "stage": stage})
        for i in range(per_module):
            concepts.append(concept(n, mid, **({"prerequisites": [f"c{n - 1}"]} if i else {})))
            n += 1
    data = {"format": "curated-roadmap-v1", "title": title, "topics": ["Testing"], "label": "Curated roadmap",
            "stages": [{"id": stage, "title": f"Stage {stage}", "outcome": "Explain it."}], "modules": mods, "concepts": concepts}
    return {**data, "partial": True} if partial else data


def videos(data: dict) -> dict[str, dict]:
    return {r["youtube_id"]: {"title": r["title"], "channel": r["channel"], "duration_s": 900}
            for c in data["concepts"] for r in c["resources"] if r["type"] == "video"}


def file_of(data: dict) -> dict:
    return {"roadmap": data, "videos": videos(data), "files": ["made-up.json"]}
