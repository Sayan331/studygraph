import configparser
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
BACKEND = ROOT / "backend"


def pins(path: Path) -> dict[str, str]:
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.\-]+)(\[[^\]]*\])?==([A-Za-z0-9_.\-+!]+)", line)
        assert match, f"not a pinned requirement: {line!r}"
        found[re.sub(r"[-_.]+", "-", match.group(1)).lower()] = match.group(3)
    return found



def test_every_direct_requirement_is_in_the_lock_file_at_the_same_version():
    direct, locked = pins(BACKEND / "requirements.txt"), pins(BACKEND / "requirements.lock")
    assert direct.items() <= locked.items()


def test_the_lock_file_is_complete_and_fully_pinned():
    locked = pins(BACKEND / "requirements.lock")
    assert len(locked) >= 100
    for must_have in ("pyjwt", "cryptography", "fastembed", "onnxruntime", "uvicorn", "httptools"):
        assert must_have in locked



@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load((DEPLOY / "compose.yaml").read_text(encoding="utf-8"))


def test_the_api_is_not_published_to_the_host(compose):
    api = compose["services"]["api"]
    assert "ports" not in api and api["expose"] == ["8000"]


def test_only_caddy_listens_on_the_internet_and_only_on_80_and_443(compose):
    assert compose["services"]["caddy"]["ports"] == ["80:80", "443:443"]


def test_the_api_trusts_exactly_caddys_fixed_address_for_the_forwarded_header(compose):
    command = compose["services"]["api"]["command"]
    assert "--proxy-headers" in command
    trusted = [c.split("=", 1)[1] for c in command if c.startswith("--forwarded-allow-ips=")]
    caddy_ip = compose["services"]["caddy"]["networks"]["edge"]["ipv4_address"]
    assert trusted == [caddy_ip.split()[0]] and "*" not in trusted[0]
    import ipaddress
    subnet = ipaddress.ip_network(compose["networks"]["edge"]["ipam"]["config"][0]["subnet"])
    assert ipaddress.ip_address(caddy_ip) in subnet


def test_docker_cannot_give_caddys_fixed_address_to_another_container(compose):
    import ipaddress
    config = compose["networks"]["edge"]["ipam"]["config"][0]
    subnet, auto = ipaddress.ip_network(config["subnet"]), ipaddress.ip_network(config["ip_range"])
    caddy_ip = ipaddress.ip_address(compose["services"]["caddy"]["networks"]["edge"]["ipv4_address"])
    assert auto.subnet_of(subnet) and caddy_ip not in auto


def test_the_shell_scripts_are_marked_executable_in_git():
    if shutil.which("git") is None:
        pytest.skip("git not available")
    listing = subprocess.run(["git", "ls-files", "-s", "--", "deploy/*.sh"], cwd=ROOT, capture_output=True, text=True)
    if listing.returncode != 0 or not listing.stdout.strip():
        pytest.skip("not a git checkout")
    modes = {line.split()[-1]: line.split()[0] for line in listing.stdout.splitlines()}
    assert modes and all(mode == "100755" for mode in modes.values()), modes


def test_one_worker_because_the_rate_limits_live_in_process_memory(compose):
    assert "--workers=1" in compose["services"]["api"]["command"]


def test_the_api_has_limits_a_healthcheck_and_reads_secrets_from_the_server_env_file(compose):
    api = compose["services"]["api"]
    assert "healthcheck" in api and api["restart"] == "unless-stopped"
    assert "STUDYGRAPH_ENV_FILE" in api["env_file"] and "/opt/studygraph/.env" in api["env_file"]
    assert "environment" not in api, "no values may be written in the compose file"


def megabytes(size: str) -> int:
    match = re.fullmatch(r"(\d+)([mg])", size)
    assert match, f"unexpected size {size!r}"
    return int(match.group(1)) * (1024 if match.group(2) == "g" else 1)


def test_the_memory_limits_fit_a_2_gb_server_with_room_for_the_system_and_swap_is_capped(compose):
    api, caddy = compose["services"]["api"], compose["services"]["caddy"]
    assert megabytes(api["mem_limit"]) + megabytes(caddy["mem_limit"]) <= 1536, "leave at least 500 MB of the 2 GB for Ubuntu and Docker"
    assert megabytes(api["memswap_limit"]) - megabytes(api["mem_limit"]) <= 512, "the API may use only a little swap"
    assert megabytes(api["mem_limit"]) >= 1024, "the API peaked near 600 MB; below this it would be killed while embedding"


def test_no_secret_looking_value_appears_in_the_deploy_folder():
    pattern = re.compile(r"(sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}|postgres(ql)?://[^\s:]+:[^\s@]+@|AIza[0-9A-Za-z_-]{20,})")
    for path in DEPLOY.iterdir():
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name



def test_caddy_forwards_to_the_api_logs_no_request_headers_and_trusts_no_proxy():
    text = (DEPLOY / "Caddyfile").read_text(encoding="utf-8")
    assert "reverse_proxy api:8000" in text and "{$API_HOST}" in text
    assert "request>headers delete" in text, "headers carry login tokens and the learner's LLM key"
    assert "trusted_proxies" not in text, "a trusted proxy would make Caddy keep a visitor-sent X-Forwarded-For"
    assert "Strict-Transport-Security" in text



def test_the_image_installs_from_the_lock_file_runs_as_a_normal_user_and_bakes_in_the_model():
    text = (DEPLOY / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim-bookworm" in text
    assert "pip install --no-deps -r requirements.lock" in text
    assert "FastEmbedder" in text and "FASTEMBED_CACHE_PATH=/opt/models" in text
    assert re.search(r"^USER app$", text, re.M)
    assert "--workers\", \"1\"" in text
    assert not re.search(r"COPY .*\.env", text)


def test_dockerignore_is_an_allowlist_that_never_lets_an_env_file_in():
    lines = [l.strip() for l in (BACKEND / ".dockerignore").read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    assert lines[0] == "*"
    allowed = {l[1:] for l in lines if l.startswith("!")}
    assert allowed == {"app", "config", "scripts", "requirements.lock"}
    assert not any("env" in a for a in allowed)



def working_bash() -> str | None:
    bash = shutil.which("bash")
    if not bash:
        return None
    try:
        probe = subprocess.run([bash, "-c", "echo ok"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return bash if probe.stdout.strip() == "ok" else None


BASH = working_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no working bash on this machine")


def run_script(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, *args], capture_output=True, text=True, timeout=60)


@needs_bash
@pytest.mark.parametrize("name", ["bootstrap.sh", "update.sh", "check_env.sh", "sample_system.sh"])
def test_shell_scripts_have_valid_syntax(name):
    result = run_script("-n", (DEPLOY / name).as_posix())
    assert result.returncode == 0, result.stderr


GOOD_ENV = """DATABASE_URL=postgresql://user:SECRETPASSWORD123@host:5432/db
SUPABASE_URL=https://example.supabase.co
YOUTUBE_API_KEY=abc
ALLOWED_ORIGINS=https://studygraph.example.dev
ALLOWED_EMAILS=a@example.com
APP_ENV=production
"""


def check_env(tmp_path: Path, text: str) -> subprocess.CompletedProcess:
    env_file = tmp_path / "server.env"
    env_file.write_text(text, encoding="utf-8", newline="\n")
    return run_script((DEPLOY / "check_env.sh").as_posix(), env_file.as_posix())


@needs_bash
def test_a_good_env_file_is_accepted(tmp_path):
    result = check_env(tmp_path, GOOD_ENV)
    assert result.returncode == 0 and "looks fine" in result.stdout


@needs_bash
@pytest.mark.parametrize("bad_line, reason", [
    ("DEV_USER_ID=0d60f430-0000-0000-0000-000000000000\n", "DEV_USER_ID"),
    ("ALLOW_DEV_BYPASS=true\n", "ALLOW_DEV_BYPASS"),
    ("SUPABASE_SECRET_KEY=sb_secret_xyz\n", "SUPABASE_SECRET_KEY"),
    ("APP_ENV=local\n", "APP_ENV"),
])
def test_an_unsafe_env_file_is_refused_and_no_value_is_printed(tmp_path, bad_line, reason):
    result = check_env(tmp_path, GOOD_ENV + bad_line)
    assert result.returncode == 1 and reason in result.stdout
    printed = result.stdout + result.stderr
    assert "SECRETPASSWORD123" not in printed and "sb_secret_xyz" not in printed and "0d60f430" not in printed


@needs_bash
def test_a_missing_value_a_wildcard_and_a_trailing_slash_are_refused(tmp_path):
    assert check_env(tmp_path, GOOD_ENV.replace("DATABASE_URL=postgresql://user:SECRETPASSWORD123@host:5432/db", "DATABASE_URL=")).returncode == 1
    assert check_env(tmp_path, GOOD_ENV.replace("https://studygraph.example.dev", "*")).returncode == 1
    assert check_env(tmp_path, GOOD_ENV.replace("https://studygraph.example.dev", "https://studygraph.example.dev/")).returncode == 1


@needs_bash
def test_allow_dev_bypass_false_and_windows_line_endings_are_fine(tmp_path):
    text = (GOOD_ENV + "ALLOW_DEV_BYPASS=false\nDEV_USER_ID=\n").replace("\n", "\r\n")
    env_file = tmp_path / "server.env"
    env_file.write_bytes(text.encode())
    assert run_script((DEPLOY / "check_env.sh").as_posix(), env_file.as_posix()).returncode == 0


@needs_bash
def test_the_sampler_summary_reads_a_recording(tmp_path):
    csv = tmp_path / "run.csv"
    csv.write_text("time,api_mem_mb,machine_used_mb,swap_used_mb,cpu_busy_pct,cpu_steal_pct,load1\n"
                   "10:00:00,500,1500,0,40.0,1.00,0.5\n10:00:02,900,1900,120,80.0,3.00,1.5\n", encoding="utf-8", newline="\n")
    result = run_script((DEPLOY / "sample_system.sh").as_posix(), "summary", csv.as_posix())
    assert result.returncode == 0, result.stderr
    assert "API container memory peak: 900 MB" in result.stdout and "swap used peak: 120 MB" in result.stdout
    assert "CPU steal: average 2.00 %, peak 3.00 %" in result.stdout


def unit(name: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string((DEPLOY / name).read_text(encoding="utf-8"))
    return parser


def test_the_youtube_refresh_writes_and_is_retried_but_not_after_a_refusal():
    service = unit("studygraph-youtube-refresh.service")
    command = service["Service"]["ExecStart"].split()
    assert command[-4:] == ["python", "-m", "scripts.refresh_youtube", "--write"] and "--all" not in command
    assert "--no-deps" in command and "-T" in command and "--rm" in command
    assert service["Service"]["Type"] == "oneshot" and service["Service"]["User"] != "root"
    assert service["Service"]["Restart"] == "on-failure" and service["Service"]["RestartPreventExitStatus"] == "2"
    assert service["Unit"]["StartLimitBurst"] == "4"


def test_the_youtube_refresh_timer_runs_every_week_and_catches_up_after_downtime():
    timer = unit("studygraph-youtube-refresh.timer")
    assert timer["Timer"]["OnCalendar"].startswith("Sun ") and timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"


def test_a_weekly_run_reaches_every_item_before_it_is_30_days_old():
    from app.limits import get_limits
    assert get_limits().youtube.refresh_after_days + 7 < 30
