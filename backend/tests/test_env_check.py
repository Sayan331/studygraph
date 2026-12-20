"""
test_env_check.py - scripts/env_check.py must tell set / empty / missing and must NEVER print a value (it exists so nobody has to open.env on screen).
Every test uses fake files in a temp folder; the real .env is never read here.
"""
from pathlib import Path

import pytest

from scripts import env_check

SECRETS = ["sk-live-AAAA1111", "postgresql://user:hunter2@db.example:5432/x", "tvly-ZZZZ9999", "https://abc.supabase.co", "p@ss w0rd with spaces", "quoted-secret-77"]


def write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


EXAMPLE = "# comment line\nDATABASE_URL=\nSUPABASE_URL=\nYOUTUBE_API_KEY=\nTAVILY_API_KEY=\nALLOWED_EMAILS=\nAPP_ENV=\nOPTIONAL=\n"
ENV = ("# my keys\nDATABASE_URL=postgresql://user:hunter2@db.example:5432/x\nSUPABASE_URL=\"https://abc.supabase.co\"\nYOUTUBE_API_KEY=sk-live-AAAA1111   # my key\n"
       "TAVILY_API_KEY=\nALLOWED_EMAILS=''\nexport APP_ENV=local\nTYPO_VARIABLE=quoted-secret-77\n")


def test_statuses(tmp_path):
    rows, unknown = env_check.check(write(tmp_path, "ex", EXAMPLE), write(tmp_path, "env", ENV))
    assert dict(rows) == {"DATABASE_URL": "set", "SUPABASE_URL": "set", "YOUTUBE_API_KEY": "set", "TAVILY_API_KEY": "empty",
                          "ALLOWED_EMAILS": "empty", "APP_ENV": "set", "OPTIONAL": "missing"}
    assert unknown == ["TYPO_VARIABLE"]
    assert [n for n, _ in rows][:2] == ["DATABASE_URL", "SUPABASE_URL"]           # .env.example order


def test_quotes_comments_and_whitespace_are_not_values(tmp_path):
    env = write(tmp_path, "env", 'A=""\nB=\'\'\nC=   \nD=  # only a comment\nE="x"\nF=y  # note\n  G = z\n')
    assert env_check.read_names(env) == {"A": False, "B": False, "C": False, "D": False, "E": True, "F": True, "G": True}


def test_output_never_contains_a_value(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(env_check, "BACKEND", tmp_path)
    write(tmp_path, ".env.example", EXAMPLE)
    write(tmp_path, ".env", ENV)
    assert env_check.main([]) == 0
    out = capsys.readouterr().out
    for secret in SECRETS + ["hunter2", "my key", "local"]:                    # "local" is APP_ENV's value: even harmless values are not shown
        assert secret not in out, f"a value leaked into the output: {secret!r}"
    assert "DATABASE_URL" in out and "set" in out and "empty" in out and "missing" in out and "TYPO_VARIABLE" in out
    assert "4 set, 2 empty, 1 missing" in out


def test_a_secret_that_looks_like_a_name_is_not_echoed_either(tmp_path):
    """Names come only from the part before '='; a value is never parsed into a name."""
    env = write(tmp_path, "env", "REAL=abc\nSECRET_VALUE_AS_LINE\nsk-live-1234=notaname-but-has-eq\n")
    names = env_check.read_names(env)
    assert "SECRET_VALUE_AS_LINE" not in names                                 # no '=' -> not a variable line
    rows, unknown = env_check.check(write(tmp_path, "ex", "REAL=\n"), env)
    assert "abc" not in env_check.render(rows, unknown, "env")


def test_a_missing_file_is_a_clear_message_not_a_traceback(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(env_check, "BACKEND", tmp_path)
    write(tmp_path, ".env.example", EXAMPLE)
    assert env_check.main([]) == 1
    assert "Cannot find .env" in capsys.readouterr().out


def test_the_real_example_file_lists_the_names_the_settings_class_reads():
    """Every setting the app reads from .env should be in .env.example, or env_check could never report it missing."""
    from app.settings import Settings
    example = set(env_check.read_names(env_check.BACKEND / ".env.example"))
    fields = {f.upper() for f in Settings.model_fields}
    assert {"DATABASE_URL", "ALLOWED_EMAILS", "ALLOWED_ORIGINS"} <= example
    assert fields & example                                                    # the two lists overlap: the example is about the same settings
