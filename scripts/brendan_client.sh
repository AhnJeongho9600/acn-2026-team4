#!/bin/bash
# Live demo helper for Brendan (Q1: T-1, Setup S3 - Client A side).
# Works on both Linux and Windows (Git Bash / MSYS2).
# Usage: ./scripts/brendan_client.sh [duration_s=30] [idle_pings=5]
set -e

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
AP_IP=${AP_IP:-192.168.50.1}

DUR=${1:-30}
IDLE_PINGS=${2:-5}

if ! [[ "$DUR" =~ ^[0-9]+$ ]] || ! [[ "$IDLE_PINGS" =~ ^[0-9]+$ ]]; then
  echo "Usage: $0 [duration_s=30] [idle_pings=5]"
  exit 1
fi

IS_WIN=0
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) IS_WIN=1 ;;
esac

run_ping() {
  local count="$1"
  local interval="$2"
  if [ "$IS_WIN" -eq 1 ]; then
    # Windows ping.exe sends 1 packet/s and uses -n
    ping -n "$count" "$AP_IP"
  else
    if [ -n "$interval" ]; then
      ping -i "$interval" -c "$count" "$AP_IP"
    else
      ping -c "$count" "$AP_IP"
    fi
  fi
}

extract_mean_rtt_ms() {
  # Handles both Linux ("rtt min/avg/max/mdev = a/b/c/d ms")
  # and Windows ("Minimum = Xms, Maximum = Yms, Average = Zms")
  awk '
    /min\/avg\/max/ {
      split($0, a, "=");
      split(a[2], b, "/");
      gsub(/[^0-9.]/, "", b[2]);
      print b[2];
      exit
    }
    /Average =/ {
      match($0, /Average = [0-9.]+ms/);
      if (RSTART > 0) {
        s = substr($0, RSTART, RLENGTH);
        gsub(/[^0-9.]/, "", s);
        print s;
        exit
      }
    }
  '
}

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

echo "=================================================================="
echo " Client A Demo (Setup S3 / T-1) -> AP=$AP_IP (duration=${DUR}s)"
echo "=================================================================="

echo "[1/3] Measuring idle RTT ($IDLE_PINGS pings)..."
run_ping "$IDLE_PINGS" "" | tee "$TMP_DIR/ping_idle.txt"
IDLE_RTT=$(extract_mean_rtt_ms < "$TMP_DIR/ping_idle.txt")
echo "  -> Idle RTT mean: ${IDLE_RTT:-N/A} ms"
echo ""

echo "[2/3] Starting iperf3 download (-R) and concurrent ping for ${DUR}s..."
iperf3 -c "$AP_IP" -p 5201 -R -t "$DUR" > "$TMP_DIR/iperf3.txt" 2>&1 &
IPERF_PID=$!

# Small delay so TCP download reaches steady state before ping finishes
sleep 2
if [ "$IS_WIN" -eq 1 ]; then
  DL_PINGS=$((DUR - 3))
  [ "$DL_PINGS" -lt 3 ] && DL_PINGS=3
  run_ping "$DL_PINGS" "" | tee "$TMP_DIR/ping_dl.txt"
else
  DL_PINGS=$(( (DUR - 3) * 10 ))
  [ "$DL_PINGS" -lt 10 ] && DL_PINGS=10
  run_ping "$DL_PINGS" "0.1" | tee "$TMP_DIR/ping_dl.txt"
fi

wait "$IPERF_PID" || true
echo ""
echo "[3/3] iperf3 summary:"
grep -E "sender|receiver" "$TMP_DIR/iperf3.txt" || cat "$TMP_DIR/iperf3.txt"

DL_RTT=$(extract_mean_rtt_ms < "$TMP_DIR/ping_dl.txt")
MBPS=$(awk '/receiver/ {for (i=1; i<=NF; i++) if ($i ~ /bits\/sec/) {print $(i-1), $i; exit}}' "$TMP_DIR/iperf3.txt")

echo ""
echo "=================================================================="
echo " Live Results:"
echo "   Idle RTT:       ${IDLE_RTT:-N/A} ms"
echo "   Download RTT:   ${DL_RTT:-N/A} ms"
echo "   Throughput:     ${MBPS:-N/A}"
if [ -n "$IDLE_RTT" ] && [ -n "$DL_RTT" ] && [ -n "$MBPS" ]; then
  awk -v idle="$IDLE_RTT" -v dl="$DL_RTT" -v tp="$MBPS" '
    BEGIN {
      split(tp, p, " ");
      val = p[1]; unit = p[2];
      mbps = val;
      if (unit ~ /^Kbits/) mbps = val / 1000.0;
      else if (unit ~ /^Gbits/) mbps = val * 1000.0;
      drtt = dl - idle;
      buf_bytes = (drtt / 1000.0) * (mbps * 1e6 / 8.0);
      printf "   Delta RTT:      %.2f ms\n", drtt;
      printf "   Total buffer:   %.0f B (%.2f KB)\n", buf_bytes, buf_bytes / 1024.0;
      printf "   Formula:        qdisc_fraction = (backlog_bytes * 8 / (%.2f * 1e6)) / (%.2f / 1000)\n", mbps, drtt;
    }
  '
fi
echo "=================================================================="
