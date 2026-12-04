#!/bin/bash
# X-1 Cross-layer: four controller/fq_codel combinations; when both are on, both
# fq_codel placements. 5 conditions x 3 reps:
#   ctrl_off pfifo_fast | ctrl_on pfifo_fast | ctrl_off fq_codel |
#   ctrl_on fq_codel under | ctrl_on fq_codel above
# Usage: sudo ./scripts/x1_session.sh <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> [under|above] <rep> [duration_s=900]
# under = fq_codel UNDER HTB (HTB leaves); above = fq_codel ABOVE HTB (on IFB).
# under/above is given only with ctrl_on fq_codel; elsewhere placement does not apply.
# After START run iperf_fetch.sh on A/B together; then run http_fetch.sh on both.
# Copy iperf3_A.txt, iperf3_B.txt, ping_A.txt, http_A.txt and http_B.txt to D.
# The duration must cover both phases. No Python client or upload API.
# Afterwards: python3 -B analysis/week2.py --x1 logs/<session_folder>
set -e
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$BASE_DIR/config/general.conf" ] && source "$BASE_DIR/config/general.conf"
WLAN_IF=${WLAN_IF:-wlp0s20f3}; AP_IP=${AP_IP:-192.168.50.1}; IFB_IF=${IFB_IF:-ifb_x1}
source "$BASE_DIR/scripts/x1_queues.sh"
source "$BASE_DIR/scripts/x_session_common.sh"
CTRL=${1:-}; QDISC=${2:-}; PLACEMENT=none; ARG=3; ITEM=X-1
if [[ "${3:-}" =~ ^(under|above)$ ]]; then PLACEMENT=$3; ARG=4; fi
REP=${!ARG:-}; ARG=$((ARG+1)); DUR=${!ARG:-900}
usage() {
  echo "Usage: sudo $0 <ctrl_off|ctrl_on> <pfifo_fast|fq_codel> [under|above] <rep> [duration>=80]"
  echo "       under|above only with ctrl_on fq_codel"; exit 1
}
[[ "$CTRL" =~ ^ctrl_(off|on)$ && "$QDISC" =~ ^(pfifo_fast|fq_codel)$ && "$REP" =~ ^[1-9][0-9]*$ && "$DUR" =~ ^[0-9]+$ ]] &&
  (( DUR >= 80 )) || usage
# Placement matters only when HTB and fq_codel are both present.
if [ "$CTRL" = ctrl_on ] && [ "$QDISC" = fq_codel ]; then
  [ "$PLACEMENT" != none ] || { echo "ctrl_on fq_codel needs a placement: under or above"; usage; }
else
  [ "$PLACEMENT" = none ] || { echo "under/above applies only to ctrl_on fq_codel"; usage; }
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ -n "${CLIENT_A_IP:-}" ] && [ -n "${CLIENT_B_IP:-}" ] || { echo "Set A/B IPs in general.conf"; exit 1; }
# Keep one raw-log folder per condition/repetition (same name format as the other items).
COND="${CTRL}_${QDISC}"; [ "$PLACEMENT" = none ] || COND="${COND}_${PLACEMENT}"
D="$BASE_DIR/logs/$(date +%Y-%m-%d_%H%M)_X-1_${COND}_r${REP}"
mkdir "$D" || { echo "$D already exists; wait one minute and retry"; exit 1; }
x1_preflight "$WLAN_IF" "$IFB_IF"
CTRL_PID=""; LOG_PID=""
# Remove IFB redirection before stopping HTB; restore the usual iperf listeners.
cleanup() {
  status=$?; trap - EXIT INT TERM
  if [ -n "$LOG_PID" ]; then kill -TERM "$LOG_PID" 2>/dev/null || true; wait "$LOG_PID" 2>/dev/null || true; fi
  x1_remove_queues "$WLAN_IF" "$IFB_IF"
  if [ -n "$CTRL_PID" ]; then kill -TERM "$CTRL_PID" 2>/dev/null || true; wait "$CTRL_PID" 2>/dev/null || true; fi
  tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
  x_stop_servers || status=1
  [ "$status" = 0 ] || echo ABORTED > "$D/state.txt"
  if [ -n "${SUDO_USER:-}" ]; then chown -R "$SUDO_USER": "$D" || true; fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Existing controller and logger are reused without changes.
tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
if [ "$CTRL" = ctrl_on ]; then
  python3 "$BASE_DIR/scripts/l2_controller.py" "$D/controller_log.csv" > "$D/controller_stdout.txt" 2>&1 &
  CTRL_PID=$!; sleep 2
  kill -0 "$CTRL_PID" || { cat "$D/controller_stdout.txt"; exit 1; }
fi
# Apply the chosen placement, then start AP-side traffic logs and the logger.
x1_install_queues "$WLAN_IF" "$IFB_IF" "$CTRL" "$QDISC" "$PLACEMENT"
x_start_servers
x_http_log
bash "$BASE_DIR/scripts/logger.sh" "$D" "$DUR" &
LOG_PID=$!
# Record configuration and AP time bounds for the offline validity checks.
printf 'item=X-1\ncondition=%s\nctrl=%s\nqdisc=%s\nplacement=%s\nrep=%s\nclient_A_ip=%s\nclient_B_ip=%s\nutc_offset=%s\ntopology=ifb-egress-v2\nstarted_epoch=%s\n' \
  "$COND" "$CTRL" "$QDISC" "$PLACEMENT" "$REP" "$CLIENT_A_IP" "$CLIENT_B_IP" "$(date +%z)" "$(date +%s.%N)" > "$D/session.txt"
x_snapshot
echo "=================================================================="
echo " X-1 $COND, r$REP -> $D"
echo " START NOW on A and B together:"
echo "   A: bash scripts/iperf_fetch.sh A 70 $AP_IP | tee iperf3_A.txt"
echo "   B: bash scripts/iperf_fetch.sh B 70 $AP_IP | tee iperf3_B.txt"
echo " After BOTH finish, start http_fetch.sh together; keep this AP session active."
echo "   A/B: bash scripts/http_fetch.sh 100 $AP_IP:8080 | tee http_A.txt (or http_B.txt)"
echo " Logging for $DUR seconds; Ctrl-C aborts."
echo "=================================================================="
# Keep the same queues/controller active through both the iperf and HTTP phases.
# The run has a fixed logging duration; analysis rejects downloads outside it.
while kill -0 "$LOG_PID" 2>/dev/null; do
  if [ -n "$CTRL_PID" ]; then kill -0 "$CTRL_PID" || { echo "Controller failed"; exit 1; }; fi
  kill -0 "$HTTP_PID" || { echo "HTTP log capture failed"; exit 1; }
  x_check_servers
  x_snapshot
  sleep 1
done
wait "$LOG_PID"
echo "ended_epoch=$(date +%s.%N)" >> "$D/session.txt"
echo COMPLETE > "$D/state.txt"
echo "Copy iperf3_A.txt, iperf3_B.txt, ping_A.txt, http_A.txt and http_B.txt into $D"
echo "Then: python3 -B analysis/week2.py --x1 $D"
