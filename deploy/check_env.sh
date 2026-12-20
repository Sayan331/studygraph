#!/usr/bin/env bash
# check_env.sh - refuse to deploy with a server env file that is unsafe or incomplete.
#
# Usage: check_env.sh ENV_FILE [--check-mode]
# It looks only at variable NAMES and at whether a value is empty or not; it never prints a value.
# Exit code 0 = fine (warnings may print), 1 = a problem was printed, nothing should be deployed.
set -u

file="${1:-}"
check_mode="${2:-}"
problems=0

fail() { echo "PROBLEM: $*"; problems=$((problems + 1)); }
warn() { echo "warning: $*"; }

[ -n "$file" ] && [ -f "$file" ] || { echo "PROBLEM: env file not found: ${file:-<none given>}"; exit 1; }

if [ "$check_mode" = "--check-mode" ]; then
  mode="$(stat -c '%a' "$file")"
  [ "$mode" = "600" ] || fail "$file has mode $mode; it holds secrets, run: chmod 600 $file"
fi

# value of NAME= (last assignment wins, like a shell would); empty output means missing or empty
value_of() { grep -E "^[[:space:]]*$1=" "$file" | tail -n 1 | sed -E "s/^[[:space:]]*$1=//; s/^[\"']//; s/[\"']?[[:space:]]*$//" ; }

for name in DATABASE_URL SUPABASE_URL ALLOWED_ORIGINS; do
  [ -n "$(value_of "$name")" ] || fail "$name is missing or empty"
done

# Things that must never exist on a deployed server.
[ -z "$(value_of DEV_USER_ID)" ] || fail "DEV_USER_ID is set; it is for a developer's PC only, remove the line"
[ -z "$(value_of SUPABASE_SECRET_KEY)" ] || fail "SUPABASE_SECRET_KEY is set; nothing in the backend uses it, remove the line"
bypass="$(value_of ALLOW_DEV_BYPASS | tr '[:upper:]' '[:lower:]')"
case "$bypass" in ""|false|0|no) ;; *) fail "ALLOW_DEV_BYPASS is switched on; remove the line" ;; esac

env_name="$(value_of APP_ENV)"
case "$env_name" in ""|production) ;; *) fail "APP_ENV must be production on a server (it is '$env_name')" ;; esac

origins="$(value_of ALLOWED_ORIGINS)"
case "$origins" in *"*"*) fail "ALLOWED_ORIGINS contains a wildcard; list the exact frontend address" ;; esac
case "$origins" in *localhost*|*127.0.0.1*) warn "ALLOWED_ORIGINS mentions localhost; fine for a test, remove it for launch" ;; esac
case "$origins" in */) fail "ALLOWED_ORIGINS ends with a slash; browsers send the address without one, so it would never match" ;; esac

[ -n "$(value_of ALLOWED_EMAILS)" ] || warn "ALLOWED_EMAILS is empty: nobody can start work, only the sample is readable"
[ -n "$(value_of YOUTUBE_API_KEY)" ] || warn "YOUTUBE_API_KEY is empty: video search will not work"

if [ "$problems" -gt 0 ]; then echo "$problems problem(s). Fix the file and run again."; exit 1; fi
echo "env file looks fine"
