"""
test_project_reading.py - how a project's repository is read safely: secrets and contact details removed, files chosen by code, GitHub's answers
(all made up here) turned into clear messages. No network.
"""
import asyncio
import base64
import json

import httpx
import pytest

from app.algorithms import redact, repo_files
from app.algorithms.repo_files import TreeFile
from app.ingestion import github
from app.ingestion.github import GitHubClient, GitHubError

# Made-up keys, put together here so that this file itself holds no key-shaped text.
FAKE_AWS = "AKIA" + "QZ7F" * 4
FAKE_GOOGLE = "AIza" + "Sy9kQ2mZ7pL4" * 3
FAKE_GITHUB = "ghp_" + "a1B2c3D4e5" * 4
FAKE_OPENAI = "sk-proj-" + "Zx81" * 8


@pytest.mark.parametrize("line", [
    f"aws_key = {FAKE_AWS}",
    f'GOOGLE_API_KEY="{FAKE_GOOGLE}"',
    f"token: {FAKE_GITHUB}",
    f"client = Client('{FAKE_OPENAI}')",
    'password = "hunter2hunter2"',
    "DB_PASSWORD=s3cretValue99",
    "DATABASE_URL=postgresql://admin:Tr0ub4dor@db.internal:5432/app",
    "blob = 'Qm9iK3Rh9ZkL0aVx7PcN2sWd5yEf8UgJ1hRt6M'",
])
def test_a_secret_is_replaced_and_only_its_line_is_reported(line):
    cleaned, hits = redact.redact_secrets(f"first\n{line}\nlast")
    assert hits == [2] and redact.SECRET_MARK in cleaned
    assert cleaned.split("\n")[0] == "first" and cleaned.split("\n")[2] == "last"
    for secret in (FAKE_AWS, FAKE_GOOGLE, FAKE_GITHUB, FAKE_OPENAI, "hunter2hunter2", "s3cretValue99", "Tr0ub4dor", "Qm9iK3Rh9ZkL0aVx7PcN2sWd5yEf8UgJ1hRt6M"):
        assert secret not in cleaned


def test_a_private_key_block_goes_whole_and_line_numbers_stay():
    text = "a\n-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\nabc\n-----END RSA PRIVATE KEY-----\nz"
    cleaned, hits = redact.redact_secrets(text)
    assert hits == [2, 3, 4, 5]
    assert cleaned.split("\n") == ["a", *[redact.SECRET_MARK] * 4, "z"]


@pytest.mark.parametrize("line", [
    'api_key = os.environ["GEMINI_API_KEY"]',
    "API_KEY=<your-key>",
    'password = "changeme"',
    "const token = process.env.TOKEN",
    "def get_token(request: Request) -> str:",
    'headers = {"Authorization": f"Bearer {token}"}',
    "import { useCallback } from 'react'",
    "https://github.com/encode/httpx/blob/master/httpx/_client.py",
    "sha256: 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
])
def test_ordinary_code_is_left_alone(line):
    assert redact.redact_secrets(line) == (line, [])


def test_contact_details_go_but_code_links_stay():
    text = "Ask asha.rao@example.com or +91 98765 43210\nSee https://fastapi.tiangolo.com and https://github.com/encode/httpx\nMe: https://linkedin.com/in/asha-rao and github.com/asharao"
    cleaned = redact.redact_contacts(text, own_words=False)
    assert "asha" not in cleaned and "98765" not in cleaned
    assert "https://fastapi.tiangolo.com" in cleaned and "github.com/encode/httpx" in cleaned
    assert len(cleaned.split("\n")) == 3


def test_from_typed_words_every_link_and_address_line_goes():
    typed = "I built it. Demo at https://my-demo.example.app\nAddress: 12 Park Road, Kolkata 700016\nCall 9876543210"
    cleaned = redact.clean_own_words(typed)
    assert "my-demo" not in cleaned and "Park Road" not in cleaned and "9876543210" not in cleaned
    assert cleaned.startswith("I built it.")


def test_ordinary_numbers_are_not_read_as_phone_numbers():
    text = "Version 3.12.4, port 8000, 1000000000 rows, commit 4f9876543210ab, 2026-12-27, limit 100_000"
    assert redact.redact_contacts(text, own_words=True) == text


# ---------------------------------------------------------------- choosing files

def files(*paths: str, size: int = 100) -> list[TreeFile]:
    return [TreeFile(path=p, sha=f"s{i}", size=size) for i, p in enumerate(paths)]


@pytest.mark.parametrize("path", [
    ".env", "backend/.env.local", "certs/server.pem", "id_rsa", "credentials.json", "config/service-account-prod.json", "secrets.yaml", ".npmrc",
    "infra/terraform.tfstate", "node_modules/react/index.js", "frontend/.next/server/app.js", "package-lock.json", "static/app.min.js",
    "logo.png", "model.bin", "dist/main.py",
])
def test_key_files_libraries_and_non_text_are_never_read(path):
    assert not repo_files.readable(path, 100, 100_000)


def test_readme_design_notes_settings_and_entry_points_come_first():
    tree = files("src/util.py", "tests/test_app.py", "app/main.py", "docs/design.md", "requirements.txt", "README.md", "LICENSE")
    assert [f.path for f in repo_files.pick(tree, "", max_files=40, max_bytes=100_000)] == [
        "README.md", "requirements.txt", "docs/design.md", "app/main.py", "src/util.py", "tests/test_app.py"]


def test_the_learners_note_moves_a_folder_up_or_out_in_code():
    tree = files("README.md", "frontend/app.tsx", "backend/core/rank.py")
    picked = [f.path for f in repo_files.pick(tree, "my part is backend/core, ignore frontend/", max_files=40, max_bytes=100_000)]
    assert picked == ["backend/core/rank.py", "README.md"]


def test_the_application_code_comes_before_tests_scripts_migrations_and_generated_files():
    tree = (files("README.md", "scripts/seed.py", "backend/scripts/probe.py", "migrations/001_init.sql", "web/api_pb2.py", "web/types.d.ts",
                  "tests/test_a.py", "conftest.py", "tools/build.sh", size=50_000)
            + files("backend/app/agents/a.py", "backend/app/db/b.py", "frontend/lib/c.ts", size=400))
    picked = [f.path for f in repo_files.pick(tree, "", max_files=4, max_bytes=100_000)]
    assert picked[0] == "README.md" and set(picked[1:]) == {"backend/app/agents/a.py", "backend/app/db/b.py", "frontend/lib/c.ts"}
    everything = [f.path for f in repo_files.pick(tree, "", max_files=40, max_bytes=100_000)]
    assert len(everything) == len(tree) and everything[-2:] == ["web/api_pb2.py", "web/types.d.ts"]          # generated files last of all


def test_the_code_is_spread_over_its_folders_not_taken_from_the_biggest_one():
    tree = (files(*[f"src/com/shop/orders/O{i}.java" for i in range(60)], size=9_000)
            + files("src/com/shop/users/User.java", "src/com/shop/pay/Pay.java", "src/com/shop/mail/Mail.java", size=1_500))
    folders = [f.path.split("/")[3] for f in repo_files.pick(tree, "", max_files=40, max_bytes=100_000)]
    assert len(folders) == 40 and {"users", "pay", "mail", "orders"} == set(folders) and folders.index("orders") == 0


def test_a_small_repository_of_scripts_is_still_read():
    tree = files("README.md", "scripts/clean.py", "scripts/train.py")
    assert len(repo_files.pick(tree, "", max_files=40, max_bytes=100_000)) == 3


def test_a_huge_repository_is_cut_to_the_file_limit():
    tree = files("README.md", *[f"src/pkg{i}/mod.py" for i in range(20_000)])
    picked = repo_files.pick(tree, "", max_files=40, max_bytes=100_000)
    assert len(picked) == 40 and picked[0].path == "README.md"


def test_a_file_over_the_size_limit_is_skipped():
    assert repo_files.pick(files("README.md", size=200_000), "", max_files=40, max_bytes=100_000) == []


# ---------------------------------------------------------------- GitHub, with made-up answers

@pytest.mark.parametrize("text,expected", [
    ("asha/notes-rag", ("asha", "notes-rag")),
    ("https://github.com/asha/notes-rag", ("asha", "notes-rag")),
    ("github.com/asha/notes-rag.git", ("asha", "notes-rag")),
    ("https://github.com/asha/notes-rag/tree/main/src?tab=readme", ("asha", "notes-rag")),
])
def test_a_repository_address_is_understood(text, expected):
    assert github.parse_repo(text) == expected


@pytest.mark.parametrize("text", [
    "https://gitlab.com/a/b", "http://127.0.0.1/a/b", "https://github.com.evil.test/a/b", "asha/..", "asha", "a/b/c", "-bad/x", "a b/c",
    "https://api.github.com/repos/a/b", "asha/notes?x=1", "../etc/passwd",
])
def test_anything_else_is_refused_before_any_request(text):
    with pytest.raises(GitHubError) as error:
        github.parse_repo(text)
    assert error.value.kind == "bad_name"


def client_for(answer) -> GitHubClient:
    return GitHubClient(transport=httpx.MockTransport(answer), clock=lambda: 1_000_000.0)


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.mark.parametrize("status,headers,kind,words", [
    (404, {}, "not_found", "private, deleted or misspelt"),
    (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1000600"}, "rate_limit", "about 10 minutes"),
    (429, {"retry-after": "30"}, "rate_limit", "used up"),
    (409, {}, "empty", "no files"),
    (500, {}, "unavailable", "status 500"),
])
def test_each_refusal_has_its_own_plain_message(status, headers, kind, words):
    client = client_for(lambda request: httpx.Response(status, headers=headers, json={"message": "x"}))
    with pytest.raises(GitHubError) as error:
        run(client.head("asha", "gone"))
    assert error.value.kind == kind and words in str(error.value)


def test_a_private_repository_is_refused_even_if_github_shows_it():
    client = client_for(lambda request: httpx.Response(200, json={"private": True, "default_branch": "main"}))
    with pytest.raises(GitHubError) as error:
        run(client.head("asha", "secret-work"))
    assert error.value.kind == "private"


def test_a_cut_off_file_list_is_refused():
    client = client_for(lambda request: httpx.Response(200, json={"truncated": True, "tree": [{"path": "a.py", "type": "blob", "sha": "1", "size": 3}]}))
    with pytest.raises(GitHubError) as error:
        run(client.tree("asha", "monorepo", "abc"))
    assert error.value.kind == "too_big" and "cut" in str(error.value)


def test_a_redirect_is_followed_only_on_githubs_api():
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.test/steal"})

    with pytest.raises(GitHubError):
        run(client_for(answer).head("asha", "moved"))
    assert seen == ["api.github.com"]


def test_no_token_is_sent_and_links_and_blobs_are_handled():
    def answer(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if "/git/trees/" in request.url.path:
            return httpx.Response(200, json={"truncated": False, "tree": [
                {"path": "a.py", "type": "blob", "mode": "100644", "sha": "1", "size": 3},
                {"path": "link", "type": "blob", "mode": "120000", "sha": "2", "size": 3},
                {"path": "src", "type": "tree", "sha": "3"}]}, headers={"x-ratelimit-remaining": "3"})
        content = b"\x00\x01" if request.url.path.endswith("bin") else "héllo".encode()
        return httpx.Response(200, content=json.dumps({"content": base64.b64encode(content).decode()}))

    async def scenario():
        client = client_for(answer)
        assert [f.path for f in await client.tree("asha", "p", "sha")] == ["a.py"]
        assert client.remaining == 3
        with pytest.raises(GitHubError):
            client.check_room(40)
        assert await client.blob("asha", "p", "txt") == "héllo" and await client.blob("asha", "p", "bin") is None
        await client.close()

    run(scenario())


def test_an_answer_that_is_too_large_is_dropped(monkeypatch):
    monkeypatch.setattr(github, "MAX_ANSWER_BYTES", 100)
    client = client_for(lambda request: httpx.Response(200, content=b"x" * 1000))
    with pytest.raises(GitHubError) as error:
        run(client.head("asha", "big"))
    assert error.value.kind == "too_big"


def test_a_line_link_is_built_from_the_checked_parts():
    assert github.line_url("asha", "p", "abc", "docs/my design.md", 3, 5) == "https://github.com/asha/p/blob/abc/docs/my%20design.md?plain=1#L3-L5"
