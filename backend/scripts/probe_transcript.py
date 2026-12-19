"""
probe_transcript.py - fetch ONE transcript with mode=native and report what came back (SPENDS 1 SUPADATA CREDIT).

Why this file exists: to test whether YouTube's `contentDetails.caption` flag (our `has_captions`) is wrong for auto-generated
captions, i.e. whether Supadata's native mode returns a transcript for a video our data marks caption-less. One request through the
normal provider (credit reserved in the ledger first, refunded on 5xx/429, 202 polling for long videos, no retries).
It prints only counts and labels, never transcript text, and saves nothing.

Run from backend/ with the venv active:  python -m scripts.probe_transcript VIDEO_ID
"""
import asyncio
import sys

from app.db.session import SessionLocal, engine
from app.ingestion.ledger import DbLedger
from app.ingestion.transcripts import SupadataProvider, TranscriptError
from app.settings import get_settings


async def main(video_id: str) -> None:
    ledger = DbLedger(SessionLocal)
    before = await ledger.used("supadata_credits")
    provider = SupadataProvider(get_settings().supadata_api_key, ledger)
    try:
        segments = await provider.fetch(video_id)
        print(f"TRANSCRIPT CAME BACK: {len(segments)} segments, {segments[-1].end_s / 60:.1f} minutes, words={sum(len(s.text.split()) for s in segments)}")
        print("labels from Supadata:", provider.last_meta)
    except TranscriptError as exc:
        print(f"NO TRANSCRIPT: {type(exc).__name__}: {exc}")
    print("credits used by this probe:", await ledger.used("supadata_credits") - before, "| total", await ledger.used("supadata_credits"))
    await engine.dispose()


asyncio.run(main(sys.argv[1])) if len(sys.argv) > 1 else sys.exit("usage: python -m scripts.probe_transcript VIDEO_ID")
