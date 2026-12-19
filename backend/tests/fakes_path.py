"""
fakes_path.py - in-memory stand-in for the path builder's database store (tests only).
"""
from app.db.path_repo import ModuleInput, SavedStep
from app.schemas.path import VideoInfo


class MemoryPathStore:
    def __init__(self, module: ModuleInput | None, videos: dict[str, VideoInfo] | None = None):
        self.module, self.videos = module, videos or {}
        self.saved: dict[str, SavedStep] = {}
        self.save_calls = 0

    async def load_module(self, roadmap_id, user_id, module_id):
        return self.module

    async def load_videos(self, youtube_ids):
        return {v: self.videos[v] for v in youtube_ids if v in self.videos}

    async def save_steps(self, roadmap_id, steps):
        self.save_calls += 1
        for step in steps:
            self.saved[step.concept_id] = step
