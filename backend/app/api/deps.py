"""
deps.py - small helpers shared by the API routers (FastAPI "dependencies").

Why this file exists:
- `current_user_id` is the ONE place that says who is calling. Until sign-in exists it returns
  the test user from DEV_USER_ID; later it will read the login token instead, and no router changes.
"""
from fastapi import HTTPException

from app.settings import get_settings


async def current_user_id() -> str:
    user_id = get_settings().dev_user_id
    if not user_id:
        raise HTTPException(status_code=500, detail="DEV_USER_ID is not set in backend/.env (sign-in is not set up yet).")
    return user_id
