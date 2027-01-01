# Deploying the API

The backend runs as two containers on one small Linux server (AWS EC2 t3.small in Mumbai, Ubuntu 24.04, 2 GB of memory, 2 burstable vCPUs): the
API (FastAPI, one worker) and Caddy in front of it, which gets and renews the HTTPS certificate. The frontend is deployed separately
(Vercel). The database is Supabase, in the same AWS region as the server.

| File | What it is |
|---|---|
| `Dockerfile` | Python 3.12 image: installs `backend/requirements.lock`, bakes in the embedding model, runs as a normal user. |
| `compose.yaml` | The two services and their network. Only Caddy is reachable from the internet (ports 80 and 443). |
| `Caddyfile` | HTTPS, security headers, a rotated access log with request headers removed, and the proxy to the API. |
| `server.env.example` | The names of the settings the server needs. The real file lives on the server only. |
| `check_env.sh` | Refuses an unsafe env file (dev bypass on, wildcard origin, missing database URL...). Never prints a value. |
| `bootstrap.sh` | Sets up a fresh Ubuntu 24.04 x86-64 server (at least 2 GB of memory): firewall, fail2ban, updates, Docker, 2 GB swap, code, env file. |
| `update.sh` | Deploys the newest code (or a given commit) and waits until the API is healthy. |
| `sample_system.sh` | Records memory, CPU and CPU-steal every 2 seconds during an acceptance test. |
| `studygraph-youtube-refresh.service`, `.timer` | Refresh the stored YouTube data every week (below). |

## First-time setup

1. Create the instance (Ubuntu 24.04, x86-64, your SSH public key imported as a key pair), attach a static IP (an Elastic IP on AWS), and open
   ports 22, 80 and 443 in the provider's firewall (an AWS security group). On a burstable AWS type (t3), set the CPU credit specification to
   **Standard** when launching: the default, Unlimited, can bill extra when credits run out. Log in as the normal user (`ubuntu`) with your key.
2. Run the setup: copy `bootstrap.sh` over (or `curl` it from the repository) and run
   `sudo bash bootstrap.sh`. It stops at once if the machine is not x86-64 Ubuntu 24.04 with about 2 GB of memory. The app runs as the user
   who typed `sudo`.
3. Log out and in again (so the new `docker` group applies), then type the secret values into `/opt/studygraph/.env`
   (`nano /opt/studygraph/.env`). The file is created with the names only.
4. `/opt/studygraph/repo/deploy/update.sh`
5. Optional hardening: `sudo bash /opt/studygraph/repo/deploy/bootstrap.sh harden-ssh` (no root login, no password login), then test a new
   login from a second window.
6. Point the DNS record for the API name (`API_HOST`, default `api.studygraph.sayansadhukhan.dev`) at the server's static IP. Port 80 must stay
   open: Let's Encrypt checks the domain over it.

Memory budget (2 GB): the API container is capped at 1.3 GB (it peaks near 600 MB while embedding), Caddy at 128 MB, the rest is Ubuntu and
Docker. A 2 GB swap file is the safety net; the API may use at most 300 MB of it.

## Updating and rolling back

```
/opt/studygraph/repo/deploy/update.sh            # newest main
/opt/studygraph/repo/deploy/update.sh abc1234    # go back to a commit
```

`GET /health` reports the commit that is running and whether login checking is on (`"auth":"jwt"`).

## Weekly YouTube refresh

YouTube's developer policy allows data from its API to be stored for 30 days. `scripts.refresh_youtube` asks again about everything older than
`youtube.refresh_after_days` (`backend/config/limits.yaml`) and removes the stored data of videos that are gone or private. It needs migration
015 and `YOUTUBE_API_KEY` in the server env file.

```
cd /opt/studygraph/repo/deploy
docker compose run --rm --no-deps api python -m scripts.refresh_youtube --all           # dry run: counts and quota cost, changes nothing
docker compose run --rm --no-deps api python -m scripts.refresh_youtube --check --all   # asks YouTube, reports what would change, writes nothing
docker compose run --rm --no-deps api python -m scripts.refresh_youtube --write --all   # first real run: every stored item
```

The dry run and the check also work before migration 015. All three print which database they are connected to on the first line. Then install the timer (Sundays 15:00 server time; a run that stops early
is tried again every 6 hours, 4 starts in all, and the next one continues where it stopped):

```
sudo cp studygraph-youtube-refresh.service studygraph-youtube-refresh.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now studygraph-youtube-refresh.timer
systemctl list-timers studygraph-youtube-refresh.timer      # when it runs next
sudo systemctl start studygraph-youtube-refresh.service     # run once now, to prove the timer's command works
journalctl -u studygraph-youtube-refresh.service            # the log of every run
```

`GET /health` shows `youtube_last_refresh` and `youtube_oldest_days`. Look at it now and then: normally it stays below 21, so a higher number means the runs are
failing (`journalctl` says why). The timer is not updated by `update.sh`; copy the two files again if they change. Going back with `update.sh`
to a commit from before the refresh: turn the timer off too (`sudo systemctl disable --now studygraph-youtube-refresh.timer`).

## Why the proxy flags matter

The API limits requests per minute per client address. Behind Caddy, every request arrives from Caddy's address, so the API reads the
visitor's address from `X-Forwarded-For`, but only when the request came from Caddy. `compose.yaml` therefore gives Caddy a fixed address
and starts uvicorn with `--proxy-headers --forwarded-allow-ips <that address>`. Trusting the header from everyone (`*`) would let a visitor
invent a new address on every request and never be limited; trusting nobody would put all visitors in one shared bucket.
`python -m scripts.check_proxy` proves both on a running server (see its docstring).

## Acceptance tests (run once on a new server, before relying on it)

All of them read existing data and spend no API credits (except where stated).

```
# record the machine while a test runs (memory, swap, CPU, CPU steal every 2 seconds)
deploy/sample_system.sh start evening
docker compose exec api python -m scripts.accept_embed --label evening      # embedding speed and peak memory, short run = burst speed
docker compose exec api python -m scripts.accept_db --url http://127.0.0.1:8000   # database distance and page times
docker compose exec -e STUDYGRAPH_ZERO_BUDGET=supadata api python -m scripts.accept_job --roadmap <id>   # one real prepare job (asks for your LLM key, hidden)
deploy/sample_system.sh stop
deploy/sample_system.sh summary /opt/studygraph/acceptance/evening-<time>.csv

# does the speed drop when the CPU burst credits run out? (about 40 minutes of full CPU)
deploy/sample_system.sh start burst
docker compose exec api python -m scripts.accept_burst --minutes 40
deploy/sample_system.sh stop

# rate limits behind the proxy
docker compose run --rm --no-deps api python -m scripts.check_proxy spoof http://api:8000
python -m scripts.check_proxy burst https://api.studygraph.sayansadhukhan.dev     # from a laptop, then check from a phone
python -m scripts.accept_db --url https://api.studygraph.sayansadhukhan.dev        # page times as a visitor sees them
```

| Check | Pass mark |
|---|---|
| embedding at burst speed | at most 25 s per hour of video; peak memory of the test process under 800 MB |
| embedding sustained (last quarter of the 40-minute run) | at most 60 s per hour of video (a module prepare embeds up to about 8 video-hours) |
| the whole machine during the tests | swap use stays small (the sampler summary shows its peak); no container is killed |
| one `select 1` to the database (median) | under 15 ms (server and database share a region) |
| sample roadmap and path reads, on the server | median at most 0.7 s, p95 at most 1.5 s |
| the same reads from a laptop over the internet | median at most 1.2 s, p95 at most 2.5 s |
| one prepare job | finishes inside the 15-minute deadline, and the extra time caused by distance is at most 10% of the job |

Run the embedding test twice at different times of day: shared CPUs can be slower at peak hours, and the slower run decides.
A t3.small earns 24 CPU credits an hour (20% of each of its 2 vCPUs), keeps at most 576, and one credit is one vCPU running flat out for a
minute. Two fully busy vCPUs therefore use 120 credits an hour and a full balance lasts about 6 hours. The 40-minute test only reaches the slow
phase if the balance is already low, so run it soon after the first setup (installing and building use credits), or run it for 7 hours or more.
Watch the instance's Monitoring tab, "CPU credit balance", during the run; the point where this script reports the speed dropping should match
the balance reaching zero there. Switch automatic reboots off while a run is in progress (`sudo bash bootstrap.sh reboot-off`) and back
on afterwards (`reboot-on`).

## What has not been run on a real server yet

The Dockerfile, compose file and Caddyfile need Docker to run, so they are covered by structural tests only (`backend/tests/test_deploy_files.py`).
`update.sh` validates the Caddyfile with `caddy validate` before starting anything, and builds before it stops the old containers.
