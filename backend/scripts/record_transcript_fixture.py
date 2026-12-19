"""
record_transcript_fixture.py - fetch ONE real Supadata transcript and save the raw response as a test fixture.

THIS SPENDS 1 SUPADATA CREDIT (recorded in the api_usage ledger, and refused if the cap is reached). Run it once, with the
on a SHORT (< 20 minutes) video that has captions and whose transcript may be stored in the repository
(for example a Creative Commons or the maintainer's own video). One request, `mode=native`, no retries.
Why this file exists: the Supadata provider is tested with synthetic responses written from the documentation; one real
response proves the real format matches what the parser expects (tests/test_transcripts.py can then replay it).

Run from backend/:  python -m scripts.record_transcript_fixture VIDEO_ID
Writes tests/fixtures/supadata_native_VIDEO_ID.json. The API key (backend/.env) is never printed.
"""
import asyncio
import json
import sys
from pathlib import Path

import httpx

from app.db.session import SessionLocal, engine
from app.ingestion.ledger import DbLedger
from app.ingestion.transcripts import BASE, segments_from_content
from app.settings import get_settings


async def main(video_id: str) -> None:
    key = get_settings().supadata_api_key
    if not key:
        sys.exit("SUPADATA_API_KEY is not set in backend/.env")
    ledger = DbLedger(SessionLocal)
    await ledger.spend("supadata_credits", 1)                   # reserve first; refused at the cap
    try:
        async with httpx.AsyncClient(timeout=60) as http:
            response = await http.get(BASE, params={"url": f"https://www.youtube.com/watch?v={video_id}", "lang": "en", "mode": "native"},
                                      headers={"x-api-key": key})
    except httpx.HTTPError as exc:
        await ledger.refund("supadata_credits", 1)
        sys.exit(f"Request failed ({type(exc).__name__}); credit refunded.")
    if response.status_code >= 500 or response.status_code == 429:
        await ledger.refund("supadata_credits", 1)
    print("HTTP", response.status_code)
    if response.status_code != 200:
        sys.exit("Not a synchronous 200 answer (long video, no captions or an error): nothing saved. Credit kept unless it was a 5xx/429.")
    body = response.json()
    segments = segments_from_content(body["content"])
    out = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / f"supadata_native_{video_id}.json"
    out.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved {out.name}: {len(segments)} segments, {segments[-1].end_s / 60:.1f} minutes, lang={body.get('lang')}, keys={sorted(body)}")
    await engine.dispose()


asyncio.run(main(sys.argv[1])) if len(sys.argv) > 1 else sys.exit("usage: python -m scripts.record_transcript_fixture VIDEO_ID")
