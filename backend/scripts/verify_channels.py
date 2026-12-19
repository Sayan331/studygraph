"""
verify_channels.py - check the seed channels against the YouTube API and write config/channels.yaml.

Why this file exists:
-: the seed list must contain only channels that really exist, with their real channel ids.
  Handles are never trusted: each candidate is looked up with channels.list (forHandle, 1 YouTube unit) and is
  kept only if YouTube returns a channel whose title matches the expected name. Anything else is reported.
- The units spent are added to the api_usage ledger (migration 006) and confirmed channels are saved in the
  `channels` table, so the later scout does not pay for the lookup again.
The YouTube key comes from backend/.env (YOUTUBE_API_KEY) and is never printed; error output never contains
the request URL (it contains the key).

Run from backend/ with the venv active:  python -m scripts.verify_channels
"""
import asyncio
import re
from datetime import date
from pathlib import Path

import httpx
import yaml
from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.settings import get_settings

CONFIG = Path(__file__).resolve().parent.parent / "config" / "channels.yaml"
API = "https://www.googleapis.com/youtube/v3/channels"

# (name the maintainer gave, handle to try, domains). The handle is a first attempt, not a fact: it is verified below.
CANDIDATES = [
    ("Krish Naik", "@krishnaik06", ["ai-ml", "rag"]),
    ("CampusX", "@campusx-official", ["ai-ml"]),
    ("3Blue1Brown", "@3blue1brown", ["ai-ml"]),
    ("Andrej Karpathy", "@AndrejKarpathy", ["ai-ml"]),
    ("StatQuest", "@statquest", ["ai-ml"]),
    ("Umar Jamil", "@umarjamilai", ["ai-ml"]),
    ("Yannic Kilcher", "@YannicKilcher", ["ai-ml"]),
    ("DeepLearning.AI", "@Deeplearningai", ["ai-ml", "rag"]),
    ("IBM Technology", "@IBMTechnology", ["ai-ml", "rag"]),
    ("freeCodeCamp", "@freecodecamp", ["ai-ml", "rag"]),
    ("LangChain", "@LangChain", ["rag"]),
    ("James Briggs", "@jamesbriggs", ["rag"]),
    ("Sam Witteveen", "@samwitteveenai", ["rag"]),
    ("sentdex", "@sentdex", ["ai-ml"]),
]


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def title_matches(expected: str, returned: str) -> bool:
    """Loose on purpose ('StatQuest with Josh Starmer' matches 'StatQuest'); strict enough to reject other channels."""
    return norm(expected) in norm(returned)


async def lookup(client: httpx.AsyncClient, key: str, handle: str) -> dict | None:
    response = await client.get(API, params={"part": "snippet,contentDetails", "forHandle": handle, "key": key})
    if response.status_code != 200:
        raise SystemExit(f"YouTube API answered HTTP {response.status_code} for {handle} (check the key and quota).")
    items = response.json().get("items") or []
    return items[0] if items else None


async def main() -> None:
    key = get_settings().youtube_api_key
    if not key:
        raise SystemExit("YOUTUBE_API_KEY is not set in backend/.env")
    confirmed, unconfirmed, units = [], [], 0
    async with httpx.AsyncClient(timeout=20) as client:
        for name, handle, domains in CANDIDATES:
            item = await lookup(client, key, handle)
            units += 1
            if item is None:
                unconfirmed.append((name, handle, "YouTube found no channel with this handle"))
                continue
            title = item["snippet"]["title"]
            if not title_matches(name, title):
                unconfirmed.append((name, handle, f"handle belongs to a differently named channel: '{title}'"))
                continue
            confirmed.append({
                "name": name, "handle": handle, "channel_id": item["id"], "title": title,
                "uploads_playlist_id": item["contentDetails"]["relatedPlaylists"]["uploads"], "domains": domains,
            })

    header = (
        "# channels.yaml - curated seed channels per domain.\n"
        "# Written by scripts/verify_channels.py: every entry was confirmed with the YouTube API\n"
        f"# (channels.list forHandle) on {date.today().isoformat()}; the channel id is what the scout uses.\n"
        "# The learner's own preferred channels always rank before these. Re-run the script after editing candidates.\n"
    )
    CONFIG.write_text(header + yaml.safe_dump({"channels": confirmed}, sort_keys=False, allow_unicode=True), encoding="utf-8")

    async with SessionLocal() as session, session.begin():
        for c in confirmed:
            await session.execute(
                text("""insert into channels (channel_id, handle, title, uploads_playlist_id, domains)
                        values (:id, :h, :t, :u, cast(:d as text[]))
                        on conflict (channel_id) do update set handle = excluded.handle, title = excluded.title,
                          uploads_playlist_id = excluded.uploads_playlist_id, domains = excluded.domains, fetched_at = now()"""),
                {"id": c["channel_id"], "h": c["handle"], "t": c["title"], "u": c["uploads_playlist_id"], "d": c["domains"]},
            )
        await session.execute(
            text("""insert into api_usage (day, service, amount) values (current_date, 'youtube_units', :n)
                    on conflict (day, service) do update set amount = api_usage.amount + excluded.amount"""),
            {"n": units},
        )
    await engine.dispose()

    print(f"YouTube units spent: {units}")
    print(f"\nCONFIRMED ({len(confirmed)}):")
    for c in confirmed:
        print(f"  {c['name']:18} {c['handle']:20} -> {c['channel_id']}  ('{c['title']}')  domains={c['domains']}")
    print(f"\nNOT CONFIRMED ({len(unconfirmed)}) - not written to channels.yaml:")
    for name, handle, why in unconfirmed:
        print(f"  {name:18} tried {handle:20} {why}")


asyncio.run(main())
