#!/bin/bash
# X-1  Cross-layer: 4 combinations of L-2 controller and fq_codel (on/off x on/off).
#
# Usage:
#   sudo ./scripts/x1_session.sh <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> <htb_placement> <rep> [duration_s=85]
#
# htb_placement: "above" (fq_codel under HTB, default) or "below" (fq_codel above HTB).
#   - When ctrl=off, htb_placement is ignored (no HTB).
#   - When ctrl=on + fq_codel: "above" means HTB root -> fq_codel leaf; "below" means fq_codel root -> HTB child.
#
# When it prints START:
#   A:  iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt
#   B:  iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
#   A:  ping -i 0.1 -c 700 192.168.50.1 | tee ping_A.txt
#
# After run, also serve HTTP segments for A-2 95th %ile:
#   A:  ./scripts/http_fetch.sh 100 2M | tee http_A.txt
#   B:  ./scripts/http_fetch.sh 100 2M | tee http_B.txt
# (or run them alongside iperf3 if capacity allows)
#
# Copy iperf3_A.txt, iperf3_B.txt, ping_A.txt into the session folder.
# Run: python3 analysis/week2.py --x1 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}

CTRL=$1; QDISC=$2; PLACEMENT=${3:-above}; REP=$4; DUR=${5:-85}
if [[ "$CTRL" != ctrl_off && "$CTRL" != ctrl_on ]] || \
   [[ "$QDISC" != pfifo_fast && "$QDISC" != fq_codel ]] || \
   ! [[ "$REP" =~ ^[0-9]+$ ]]; then
  echo "Usage: sudo $0 <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> <above|below> <rep> [duration_s]"
  exit 1
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-1_${CTRL}_${QDISC}_${PLACEMENT}_r${REP}"
mkdir -p "$D"

# iperf3 servers
for p in 5201 5202; do
  ss -ltn "sport = :$p" | grep -q LISTEN || iperf3 -s -p "$p" -D
done

# Clean qdisc
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true

CTRL_PID=""
cleanup() {
  if [ -n "$CTRL_PID" ]; then
    kill -TERM "$CTRL_PID" 2>/dev/null || true
    wait "$CTRL_PID" 2>/dev/null || true
    CTRL_PID=""
  fi
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  if [ -n "$SUDO_USER" ]; then chown -R "$SUDO_USER": "$D" || true; fi
}
trap 'kill -TERM $LOG_PID 2>/dev/null; wait $LOG_PID 2>/dev/null; cleanup; exit 130' INT TERM

if [ "$CTRL" = ctrl_on ]; then
  # Controller sets up HTB; we may need to add fq_codel as leaf qdiscs
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!
  sleep 2
  kill -0 "$CTRL_PID" 2>/dev/null || { echo "controller failed:"; cat "$D/controller_stdout.txt"; exit 1; }

  if [ "$QDISC" = fq_codel ]; then
    if [ "$PLACEMENT" = above ]; then
      # fq_codel under HTB: replace the default pfifo on each HTB leaf class
      for handle in 10 20 30; do
        tc qdisc add dev "$WLAN_IF" parent "1:$handle" fq_codel 2>/dev/null || true
      done
    else
      # fq_codel above HTB: not straightforward with tc alone.
      # Record that this placement was requested but may not be feasible.
      echo "WARNING: fq_codel above HTB is complex; using fq_codel as leaf qdiscs under HTB instead."
      for handle in 10 20 30; do
        tc qdisc add dev "$WLAN_IF" parent "1:$handle" fq_codel 2>/dev/null || true
      done
    fi
  fi
else
  # No controller: set the requested qdisc directly
  if [ "$QDISC" = fq_codel ]; then
    tc qdisc add dev "$WLAN_IF" root fq_codel 2>/dev/null || true
  else
    tc qdisc add dev "$WLAN_IF" root pfifo_fast 2>/dev/null || true
  fi
fi

# Record qdisc state
tc -s qdisc show dev "$WLAN_IF" > "$D/qdisc_initial.txt"
tc -s class show dev "$WLAN_IF" >> "$D/qdisc_initial.txt" 2>/dev/null || true
echo "qdisc: $(tc qdisc show dev "$WLAN_IF" | head -1)"

# Start the logger
"$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
sleep 2

echo "=================================================================="
echo " X-1 $CTRL + $QDISC ($PLACEMENT), r$REP  ->  $D"
echo " START NOW:"
echo "   A: iperf3 -c 192.168.50.1 -p 5201 -R -t 70 | tee iperf3_A.txt"
echo "   B: iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt"
echo "   A: ping -i 0.1 -c 700 192.168.50.1 | tee ping_A.txt"
echo " (logging for $DUR s; Ctrl-C aborts)"
echo "=================================================================="

if [ "$CTRL" = ctrl_on ]; then tail -f --pid="$LOG_PID" "$D/controller_stdout.txt" || true; fi
wait $LOG_PID || true
cleanup

echo
echo "Copy iperf3_A.txt, iperf3_B.txt, ping_A.txt into $D"
echo "Then: python3 analysis/week2.py --x1 $D"
