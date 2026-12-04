#!/usr/bin/env bash
# A-1 (Application Layer - DNS) AP-side measurement orchestrator.
#
# Replaces the running AP dnsmasq instance with a session-scoped test instance
# (fresh cache, extra query logging, and condition-specific cache-size /
# min-cache-ttl), runs scripts/logger.sh for the session, and restores the
# original AP dnsmasq on exit or interruption.
#
# Usage:
#   sudo ./scripts/measure_a1.sh <hit|miss|disabled|ttl> <rep> [duration_s=180] [min_ttl=600]
#
# Client side (Client B, Ubuntu):
#   Run the printed scripts/dns_fetch.sh command when prompted, then copy
#   dns_client.txt into the created session folder and run:
#     python3 analysis/week3.py --a1 <session_dir>

set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "$BASE_DIR/config/general.conf" ]]; then
  # shellcheck source=/dev/null
  source "$BASE_DIR/config/general.conf"
fi

AP_IP="${AP_IP:-192.168.50.1}"
WLAN_IF="${WLAN_IF:-wlp0s20f3}"
RUNTIME_CONF="/tmp/dnsmasq_ap.conf"
RUNTIME_PID="/tmp/dnsmasq_ap.pid"

die() {
  echo "ERROR: $*" >&2
  exit 1
}

usage() {
  cat >&2 <<EOF
Usage: sudo $0 <hit|miss|disabled|ttl> <rep> [duration_s>=120] [min_ttl=1..3600]
  hit       Repeated query for the same domain (cache-size=1000)
  miss      100 distinct real domains (cache-size=1000)
  disabled  Caching disabled (cache-size=0)
  ttl       Repeated query with min-cache-ttl=<min_ttl> (cache-size=1000)
EOF
  exit 1
}

MODE="${1:-}"
REP="${2:-}"
DUR="${3:-180}"
MIN_TTL="${4:-600}"

[[ "$MODE" =~ ^(hit|miss|disabled|ttl)$ ]] || usage
[[ "$REP" =~ ^[1-9][0-9]*$ ]] || usage
[[ "$DUR" =~ ^[0-9]+$ ]] && (( DUR >= 120 )) || usage
[[ "$MIN_TTL" =~ ^[0-9]+$ ]] && (( MIN_TTL >= 1 && MIN_TTL <= 3600 )) || usage
[[ "$(id -u)" -eq 0 ]] || die "Must be run as root (use sudo)."

# Verify the AP dnsmasq instance started by config/start_ap.sh is active.
[[ -f "$RUNTIME_CONF" && -f "$RUNTIME_PID" ]] || die "AP dnsmasq files not found; run config/start_ap.sh first."
OLD_PID="$(<"$RUNTIME_PID")"
[[ "$OLD_PID" =~ ^[1-9][0-9]*$ ]] || die "Invalid PID in $RUNTIME_PID."
[[ "$(cat "/proc/$OLD_PID/comm" 2>/dev/null || true)" == "dnsmasq" ]] || die "PID $OLD_PID is not dnsmasq."
tr '\0' '\n' < "/proc/$OLD_PID/cmdline" | grep -Fxq "$RUNTIME_CONF" || die "PID $OLD_PID is not using $RUNTIME_CONF."

SESSION_DIR="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_A-1_${MODE}_r${REP}"
mkdir "$SESSION_DIR" || die "Session directory $SESSION_DIR already exists; wait a minute and retry."

CACHE_SIZE=1000
[[ "$MODE" == "disabled" ]] && CACHE_SIZE=0

cp "$RUNTIME_CONF" "$SESSION_DIR/dnsmasq_original.conf"

# Preserve DHCP, static leases, interface binding, and upstream DNS settings;
# override only caching and query-logging directives for this measurement.
# no-resolv: forward only to the server= line (8.8.8.8). Without it dnsmasq also
# reads /etc/resolv.conf and forwards to systemd-resolved (127.0.0.53), whose own
# cache would answer "miss" and "disabled" queries like cache hits.
{
  grep -vE '^[[:space:]]*(cache-size|min-cache-ttl|log-facility|log-queries|no-resolv)(=|[[:space:]]*$)' "$RUNTIME_CONF"
  echo "no-resolv"
  echo "cache-size=$CACHE_SIZE"
  echo "log-queries=extra"
  echo "log-facility=-"
  if [[ "$MODE" == "ttl" ]]; then
    echo "min-cache-ttl=$MIN_TTL"
  fi
} > "$SESSION_DIR/dnsmasq_test.conf"

dnsmasq --test -C "$SESSION_DIR/dnsmasq_test.conf" >/dev/null

cat > "$SESSION_DIR/session.txt" <<EOF
item=A-1
condition=$MODE
rep=$REP
duration_s=$DUR
cache_size=$CACHE_SIZE
min_ttl=$MIN_TTL
ap_ip=$AP_IP
wlan_if=$WLAN_IF
utc_offset=$(date +%z)
EOF

DNS_PID=""
LOG_PID=""
RESTORE_NEEDED=0

stop_pid() {
  local pid="${1:-}"
  [[ -n "$pid" ]] || return 0
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid" 2>/dev/null || true
    for ((i = 0; i < 50; i++)); do
      [[ ! -e "/proc/$pid" ]] && break
      [[ "$(awk '{print $3}' "/proc/$pid/stat" 2>/dev/null || true)" == "Z" ]] && break
      sleep 0.1
    done
    wait "$pid" 2>/dev/null || true
  fi
}

cleanup() {
  local status=$?
  trap - EXIT INT TERM

  stop_pid "$LOG_PID"
  stop_pid "$DNS_PID"

  if [[ "$RESTORE_NEEDED" -eq 1 ]]; then
    if ! dnsmasq -C "$RUNTIME_CONF" --pid-file="$RUNTIME_PID"; then
      echo "ERROR: Failed to restore AP dnsmasq. Run: sudo $BASE_DIR/config/start_ap.sh" >&2
      status=1
    fi
  fi

  if [[ "$status" -ne 0 && -d "$SESSION_DIR" ]]; then
    echo "ABORTED" > "$SESSION_DIR/state.txt"
  fi
  if [[ -n "${SUDO_USER:-}" && -d "$SESSION_DIR" ]]; then
    chown -R "$SUDO_USER": "$SESSION_DIR" || true
  fi
  exit "$status"
}

trap cleanup EXIT
trap 'exit 130' INT TERM

# Stop the original dnsmasq so the test instance starts with an empty cache.
stop_pid "$OLD_PID"
RESTORE_NEEDED=1

dnsmasq --keep-in-foreground -C "$SESSION_DIR/dnsmasq_test.conf" --pid-file="$SESSION_DIR/dnsmasq.pid" \
  > "$SESSION_DIR/dnsmasq_queries.txt" 2>&1 &
DNS_PID=$!
sleep 1
kill -0 "$DNS_PID" 2>/dev/null || {
  cat "$SESSION_DIR/dnsmasq_queries.txt" >&2 || true
  die "Test dnsmasq failed to start."
}

bash "$BASE_DIR/scripts/logger.sh" "$SESSION_DIR" "$DUR" &
LOG_PID=$!
echo "started_epoch=$(date +%s.%N)" >> "$SESSION_DIR/session.txt"

echo "=================================================================="
echo " A-1 ($MODE, r$REP) -> $SESSION_DIR"
echo " Run on Client B (Ubuntu, connected to AP Wi-Fi):"
case "$MODE" in
  miss)
    echo "   bash scripts/dns_fetch.sh miss domains.txt $AP_IP | tee dns_client.txt"
    ;;
  ttl)
    echo "   bash scripts/dns_fetch.sh ttl REAL_DOMAIN $AP_IP AUTHORITATIVE_IP | tee dns_client.txt"
    ;;
  *)
    echo "   bash scripts/dns_fetch.sh $MODE REAL_DOMAIN $AP_IP | tee dns_client.txt"
    ;;
esac
echo " Logging for ${DUR}s (Ctrl-C aborts and restores AP DNS)."
echo "=================================================================="

while kill -0 "$LOG_PID" 2>/dev/null; do
  kill -0 "$DNS_PID" 2>/dev/null || die "Test dnsmasq exited unexpectedly."
  sleep 1
done

wait "$LOG_PID"
kill -0 "$DNS_PID" 2>/dev/null || die "Test dnsmasq exited before session completion."

echo "ended_epoch=$(date +%s.%N)" >> "$SESSION_DIR/session.txt"
echo "COMPLETE" > "$SESSION_DIR/state.txt"

echo "Done. Copy dns_client.txt from Client B to: $SESSION_DIR"
echo "Analyze with: python3 analysis/week3.py --a1 $SESSION_DIR"
