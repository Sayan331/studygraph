"""Fetch one transcript for inspection."""
import asyncio
import sys

from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.ingestion.ingest import DbStore
from app.ingestion.ledger import DbLedger
from app.ingestion.transcripts import SupadataProvider, TranscriptError
from app.schemas.resources import VideoMeta
from app.settings import get_settings


async def main(video_id: str) -> None:
    ledger = DbLedger(SessionLocal)
    before = await ledger.used("supadata_credits")
    provider = SupadataProvider(get_settings().supadata_api_key, ledger)
    try:
        segments = await provider.fetch(video_id)
        print(f"TRANSCRIPT CAME BACK: {len(segments)} segments, {segments[-1].end_s / 60:.1f} minutes, words={sum(len(s.text.split()) for s in segments)}")
        print("labels from Supadata:", provider.last_meta)
        # Save the paid transcript with its real metadata so the upsert cannot overwrite it.
        async with SessionLocal() as session:
            row = (await session.execute(text("select title, coalesce(channel_id, ''), coalesce(duration_s, 0), has_captions from resources where youtube_id = :y"),
                                         {"y": video_id})).first()
        if row is None:
            print("WARNING: video not in the catalogue, so its transcript could NOT be saved (nothing to attach it to).")
        else:
            await DbStore(SessionLocal).save_raw(VideoMeta(youtube_id=video_id, title=row[0], channel_id=row[1], duration_s=row[2], has_captions=row[3]), segments, "supadata")
            print("saved raw segments to the database (state 'raw'; the next resolve completes it without a credit)")
    except TranscriptError as exc:
        print(f"NO TRANSCRIPT: {type(exc).__name__}: {exc}")
    print("credits used by this probe:", await ledger.used("supadata_credits") - before, "| total", await ledger.used("supadata_credits"))
    await engine.dispose()


asyncio.run(main(sys.argv[1])) if len(sys.argv) > 1 else sys.exit("usage: python -m scripts.probe_transcript VIDEO_ID")
