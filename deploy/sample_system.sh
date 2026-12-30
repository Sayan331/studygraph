#!/usr/bin/env bash











set -euo pipefail

dir="${ACCEPT_DIR:-/opt/studygraph/acceptance}"
pidfile="$dir/.sampler.pid"

cpu_line() { awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8+$9, $5+$6, $9}' /proc/stat; }

record() {
  local file="$1" cid prev_total prev_idle prev_steal total idle steal mem_api mem_used swap_used busy st
  cid="$(docker compose -f "$(dirname "$0")/compose.yaml" ps -q api)"
  echo "time,api_mem_mb,machine_used_mb,swap_used_mb,cpu_busy_pct,cpu_steal_pct,load1" > "$file"
  read -r prev_total prev_idle prev_steal < <(cpu_line)
  while true; do
    sleep 2
    read -r total idle steal < <(cpu_line)
    busy="$(awk -v t=$((total - prev_total)) -v i=$((idle - prev_idle)) 'BEGIN{ if (t>0) printf "%.1f", 100*(t-i)/t; else print 0 }')"
    st="$(awk -v t=$((total - prev_total)) -v s=$((steal - prev_steal)) 'BEGIN{ if (t>0) printf "%.2f", 100*s/t; else print 0 }')"
    prev_total=$total; prev_idle=$idle; prev_steal=$steal
    mem_api="$(docker stats --no-stream --format '{{.MemUsage}}' "$cid" 2>/dev/null | awk '{v=$1; if (v ~ /GiB/) {sub(/GiB/,"",v); v*=1024} else {sub(/MiB/,"",v)} printf "%.0f", v}')"
    mem_used="$(free -m | awk '/^Mem:/{print $3}')"
    swap_used="$(free -m | awk '/^Swap:/{print $3}')"
    echo "$(date +%H:%M:%S),${mem_api:-0},$mem_used,${swap_used:-0},$busy,$st,$(cut -d' ' -f1 /proc/loadavg)" >> "$file"
  done
}

case "${1:-}" in
  start)
    label="${2:?give a label, e.g. evening}"
    mkdir -p "$dir"
    file="$dir/${label}-$(date +%Y%m%d-%H%M).csv"
    echo "uptime since: $(uptime -s)  (must be the same before and after a run: no reboot)" | tee "$file.info"
    nohup "$0" _record "$file" >/dev/null 2>&1 &
    echo $! > "$pidfile"
    echo "recording to $file (pid $(cat "$pidfile")); stop with: $0 stop"
    ;;
  _record) record "$2" ;;
  stop)
    [ -f "$pidfile" ] || { echo "not running"; exit 0; }
    kill "$(cat "$pidfile")" 2>/dev/null || true
    rm -f "$pidfile"
    echo "stopped. uptime since: $(uptime -s)"
    ;;
  summary)
    file="${2:?give the CSV file}"
    awk -F, 'NR>1 { n++; if ($2>pm) pm=$2; if ($3>mm) mm=$3; if ($4>sw) sw=$4; if ($5>pb) pb=$5; sb+=$5; if ($6>ps) ps=$6; ss+=$6; if ($7>pl) pl=$7 }
             END { if (n==0) { print "no samples"; exit 1 }
                   printf "samples: %d (about %d minutes)\nAPI container memory peak: %d MB\nmachine memory used peak: %d MB\nswap used peak: %d MB\nCPU busy: average %.1f %%, peak %.1f %%\nCPU steal: average %.2f %%, peak %.2f %%\nload (1 min) peak: %.2f\n", n, n*2/60, pm, mm, sw, sb/n, pb, ss/n, ps, pl }' "$file"
    ;;
  *) echo "Usage: $0 start LABEL | stop | summary FILE"; exit 1 ;;
esac
