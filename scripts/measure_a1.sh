#!/bin/bash
# A-1 DNS: one AP session, like measure_t1.sh / measure_t3.sh.
# Usage: sudo ./scripts/measure_a1.sh <hit|miss|disabled|ttl> <rep> [duration_s=180] [min_ttl=600]
# When START is printed, run dns_fetch.sh on Client B (Ubuntu). Afterwards copy
# dns_client.txt to the printed folder and run analysis/week3.py --a1 DIR.
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
AP_IP=${AP_IP:-192.168.50.1}
MODE=${1:-}; REP=${2:-}; DUR=${3:-180}; MIN_TTL=${4:-600}
if [[ ! "$MODE" =~ ^(hit|miss|disabled|ttl)$ ]] ||
   ! [[ "$REP" =~ ^[1-9][0-9]*$ && "$DUR" =~ ^[0-9]+$ && "$MIN_TTL" =~ ^[0-9]+$ ]] ||
   (( DUR < 120 || MIN_TTL < 1 || MIN_TTL > 3600 )); then
  echo "Usage: sudo $0 <hit|miss|disabled|ttl> <rep> [duration>=120] [min_ttl=1..3600]"; exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
# Identify the dnsmasq instance created by config/start_ap.sh before replacing it.
RUNTIME=/tmp/dnsmasq_ap.conf
PIDFILE=/tmp/dnsmasq_ap.pid
[ -f "$RUNTIME" ] && [ -f "$PIDFILE" ] || { echo "Start the AP first."; exit 1; }
OLD_PID=$(cat "$PIDFILE")
[[ "$OLD_PID" =~ ^[1-9][0-9]*$ ]] && [ "$(cat "/proc/$OLD_PID/comm" 2>/dev/null)" = dnsmasq ] || {
  echo "Cannot identify the AP dnsmasq process."; exit 1;
}
tr '\0' '\n' < "/proc/$OLD_PID/cmdline" | grep -Fxq "$RUNTIME" || {
  echo "PID does not belong to the expected AP configuration."; exit 1;
}
D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_A-1_${MODE}_r${REP}"
mkdir "$D" || { echo "$D already exists; wait one minute and retry"; exit 1; }
cp "$RUNTIME" "$D/dnsmasq_original.conf"
# Keep DHCP, fixed IPs and upstream DNS unchanged. Only this session's copy
# changes; restore the original daemon on normal completion or interruption.
grep -vE '^[[:space:]]*(cache-size|min-cache-ttl|log-facility|log-queries)(=|[[:space:]]*$)' "$RUNTIME" > "$D/dnsmasq_test.conf"
# hit/miss use normal caching; disabled forwards every query without caching.
# Extra query logging identifies the client and cache/forwarding result per query.
SIZE=1000; [ "$MODE" != disabled ] || SIZE=0
printf 'cache-size=%s\nlog-queries=extra\nlog-facility=-\n' "$SIZE" >> "$D/dnsmasq_test.conf"
[ "$MODE" != ttl ] || echo "min-cache-ttl=$MIN_TTL" >> "$D/dnsmasq_test.conf"
dnsmasq --test -C "$D/dnsmasq_test.conf"
printf 'item=A-1\ncondition=%s\nrep=%s\nmin_ttl=%s\n' "$MODE" "$REP" "$MIN_TTL" > "$D/session.txt"
DNS_PID=""; LOG_PID=""; RESTORE=0
# Restore the saved AP DNS service on success, error or interruption.
cleanup() {
  status=$?
  trap - EXIT INT TERM
  for pid in "$LOG_PID" "$DNS_PID"; do
    if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
  if [ "$RESTORE" = 1 ]; then
    if ! dnsmasq -C "$RUNTIME" --pid-file="$PIDFILE"; then
      echo "ERROR: DNS restore failed. Run sudo ./config/start_ap.sh after checking the error." >&2
      status=1
    fi
  fi
  [ "$status" = 0 ] || echo "ABORTED" > "$D/state.txt"
  if [ -n "${SUDO_USER:-}" ]; then chown -R "$SUDO_USER": "$D" || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
# Start each condition with a fresh cache and retain the test daemon's query log.
kill -TERM "$OLD_PID"
RESTORE=1
for ((i=0; i<50; i++)); do
  [ ! -e "/proc/$OLD_PID" ] && break
  [ "$(awk '{print $3}' "/proc/$OLD_PID/stat" 2>/dev/null)" = Z ] && break
  sleep 0.1
done
dnsmasq --keep-in-foreground -C "$D/dnsmasq_test.conf" --pid-file="$D/dnsmasq.pid" > "$D/dnsmasq_queries.txt" 2>&1 &
DNS_PID=$!
sleep 1
kill -0 "$DNS_PID" 2>/dev/null || { cat "$D/dnsmasq_queries.txt"; exit 1; }
bash "$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
echo "started_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo "=================================================================="
echo " A-1 $MODE, r$REP -> $D"
echo " START NOW on Client B (Ubuntu, connected to the AP Wi-Fi):"
if [ "$MODE" = miss ]; then
  echo " bash scripts/dns_fetch.sh miss domains.txt $AP_IP | tee dns_client.txt"
elif [ "$MODE" = ttl ]; then
  echo " bash scripts/dns_fetch.sh ttl REAL_DOMAIN $AP_IP AUTHORITATIVE_IP | tee dns_client.txt"
else
  echo " bash scripts/dns_fetch.sh $MODE REAL_DOMAIN $AP_IP | tee dns_client.txt"
fi
echo " Logging for $DUR seconds; Ctrl-C aborts. Keep this session running."
echo "=================================================================="
# B must complete its queries while this DNS configuration and logger are active.
while kill -0 "$LOG_PID" 2>/dev/null; do
  kill -0 "$DNS_PID" 2>/dev/null || { echo "dnsmasq stopped unexpectedly"; exit 1; }
  sleep 1
done
wait "$LOG_PID"
kill -0 "$DNS_PID"
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo COMPLETE > "$D/state.txt"
echo "Copy dns_client.txt from Client B into the AP folder: $D"
echo "Then: python3 analysis/week3.py --a1 $D"
