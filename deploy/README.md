# Deploying the API

The backend runs as two containers on one Linux server: the API (FastAPI, one worker) and Caddy in front of it, which gets and
renews the HTTPS certificate. The frontend is deployed separately (Vercel). The database is Supabase.

| File | What it is |
|---|---|
| `Dockerfile` | Python 3.12 image: installs `backend/requirements.lock`, bakes in the embedding model, runs as a normal user. |
| `compose.yaml` | The two services and their network. Only Caddy is reachable from the internet (ports 80 and 443). |
| `Caddyfile` | HTTPS, security headers, a rotated access log with request headers removed, and the proxy to the API. |
| `server.env.example` | The names of the settings the server needs. The real file lives on the server only. |
| `check_env.sh` | Refuses an unsafe env file (dev bypass on, wildcard origin, missing database URL...). Never prints a value. |
| `bootstrap.sh` | Sets up a fresh Ubuntu 24.04 x86-64 server: user, firewall, fail2ban, updates, Docker, swap, code, env file. |
| `update.sh` | Deploys the newest code (or a given commit) and waits until the API is healthy. |
| `sample_system.sh` | Records memory, CPU and CPU-steal every 2 seconds during an acceptance test. |

## First-time setup

1. On a new Ubuntu 24.04 server, as root: copy `bootstrap.sh` over (or `curl` it from the repository) and run `bash bootstrap.sh`.
   It stops at once if the machine is not x86-64.
2. Log in as `deploy` from a second window and check that it works.
3. As `deploy`, type the secret values into `/opt/studygraph/.env` (`nano /opt/studygraph/.env`). The file is created with the names only.
4. `/opt/studygraph/repo/deploy/update.sh`
5. Back as root: `bash bootstrap.sh harden-ssh` (disables root and password logins), then test a new login.
6. Point the DNS record for the API name (`API_HOST`, default `api.studygraph.sayansadhukhan.dev`) at the server. Port 80 must stay open: Let's Encrypt checks the domain over it.

## Updating and rolling back

```
/opt/studygraph/repo/deploy/update.sh            # newest main
/opt/studygraph/repo/deploy/update.sh abc1234    # go back to a commit
```

`GET /health` reports the commit that is running and whether login checking is on (`"auth":"jwt"`).

## Why the proxy flags matter

The API limits requests per minute per client address. Behind Caddy, every request arrives from Caddy's address, so the API reads the
visitor's address from `X-Forwarded-For`, but only when the request came from Caddy. `compose.yaml` therefore gives Caddy a fixed address
and starts uvicorn with `--proxy-headers --forwarded-allow-ips <that address>`. Trusting the header from everyone (`*`) would let a visitor
invent a new address on every request and never be limited; trusting nobody would put all visitors in one shared bucket.
`python -m scripts.check_proxy` proves both on a running server (see its docstring).

## Acceptance tests (run once on a new server, before committing to a long contract)

All three read existing data and spend no API credits.

```
# record the machine while a test runs
deploy/sample_system.sh start evening
docker compose exec api python -m scripts.accept_embed --label evening      # embedding speed and peak memory
docker compose exec api python -m scripts.accept_db --url http://127.0.0.1:8000   # database distance and page times
docker compose exec -e STUDYGRAPH_ZERO_BUDGET=supadata api python -m scripts.accept_job --roadmap <id>   # one real prepare job (asks for your LLM key, hidden)
deploy/sample_system.sh stop
deploy/sample_system.sh summary /opt/studygraph/acceptance/evening-<time>.csv

# rate limits behind the proxy
docker compose run --rm --no-deps api python -m scripts.check_proxy spoof http://api:8000
python -m scripts.check_proxy burst https://api.studygraph.sayansadhukhan.dev     # from a laptop, then check from a phone
python -m scripts.accept_db --url https://api.studygraph.sayansadhukhan.dev        # page times as a visitor sees them
```

The database is in Mumbai and the server in Singapore, so a query costs about 55-75 ms instead of 2-3 ms. The tests therefore judge by
what a learner feels, not by ping:

| Check | Pass mark |
|---|---|
| one `select 1` (median) | under 100 ms (only a sanity check on the route) |
| sample roadmap and path reads, on the server | median at most 1.0 s, p95 at most 2.0 s |
| the same reads from a laptop over the internet | median at most 1.8 s, p95 at most 3.5 s |
| one prepare job | finishes inside the 15-minute deadline, and the extra time caused by the distance is at most 10% of the job |
| embedding | at most 12 s per hour of video; peak memory under 1.2 GB |

Run the embedding test twice at different times of day: shared CPUs can be slower at peak hours, and the slower run decides.
Switch automatic reboots off while a run is in progress (`bash bootstrap.sh reboot-off`) and back on afterwards (`reboot-on`).

## What has not been run on a real server yet

The Dockerfile, compose file and Caddyfile need Docker to run, so they are covered by structural tests only (`backend/tests/test_deploy_files.py`).
`update.sh` validates the Caddyfile with `caddy validate` before starting anything, and builds before it stops the old containers.
