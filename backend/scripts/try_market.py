"""
try_market.py - run the market analyst by hand.

Run from backend/ with the venv active:  python -m scripts.try_market
"""
import asyncio
import getpass

from app.agents.market_analyst import analyse


async def main() -> None:
    key = getpass.getpass("Gemini key (hidden as you paste): ").strip()
    domain = input("Domain (e.g. machine learning and AI)> ").strip() or "machine learning and AI"
    role = input("Target role (e.g. ML engineer)> ").strip()

    r = await analyse(domain, role, provider="gemini", api_key=key)
    snap = r.value
    fundamentals = sum(1 for s in snap.skills if s.category == "fundamental")
    print(f"\n{snap.domain} | verified={snap.verified} | {len(snap.skills)} skills, {fundamentals} fundamentals\n")
    for s in sorted(snap.skills, key=lambda s: s.weight, reverse=True):
        print(f"{s.weight:.2f}  {s.category:<11}  {s.trend:<7}  {s.skill}  - {s.note}")
    print(f"\n{len(r.calls)} LLM call(s), {r.seconds}s")


asyncio.run(main())