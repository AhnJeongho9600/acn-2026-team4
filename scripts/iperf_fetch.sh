#!/bin/bash
# X-1/X-2 client: same shell/tee/copy workflow as http_fetch.sh.
# Usage: bash scripts/iperf_fetch.sh <A|B> [duration_s=70] [server=192.168.50.1]
#   A: ... | tee iperf3_A.txt   (also writes ping_A.txt)
#   B: ... | tee iperf3_B.txt
# Run in Linux Bash or Windows Git Bash. Requires iperf3 --forceflush.
# Original iperf/ping lines are retained, with capture timestamps on separate
# comment lines. No Python, clock service, API, or automatic file upload.
set -o pipefail
ROLE=${1:-}; DUR=${2:-70}; SERVER=${3:-192.168.50.1}
if [[ "$ROLE" != A && "$ROLE" != B ]] || ! [[ "$DUR" =~ ^[0-9]+$ ]] || (( DUR < 60 )); then
  echo "Usage: $0 <A|B> [duration>=60] [server]"; exit 1
fi
command -v iperf3 >/dev/null || { echo "iperf3 must be on PATH"; exit 1; }
# Separate ports allow A and B to download concurrently from two AP servers.
PORT=5201; [ "$ROLE" != B ] || PORT=5202
# Attach the local capture time without changing the original iperf/ping line.
stamp() {
  while IFS= read -r line || [ -n "$line" ]; do
    printf '# epoch=%s\n%s\n' "$(date +%s.%N)" "$line"
  done
}
PING_PID=""; PING_LOG_PID=""
# Stop ping and drain its timestamp writer before marking the client run complete.
cleanup() {
  if [ -n "$PING_PID" ]; then
    kill -TERM "$PING_PID" 2>/dev/null || true
    wait "$PING_PID" 2>/dev/null || true
    PING_PID=""
  fi
  if [ -n "$PING_LOG_PID" ]; then wait "$PING_LOG_PID" 2>/dev/null || true; PING_LOG_PID=""; fi
}
trap cleanup EXIT
trap 'echo "# ERROR: interrupted"; exit 130' INT TERM
echo "# role=$ROLE duration=$DUR server=$SERVER"
echo "# started_epoch=$(date +%s.%N)"
if [ "$ROLE" = A ]; then
  # Save loaded RTT samples separately; native Windows and Linux ping flags differ.
  exec 3> >(stamp > ping_A.txt)
  PING_LOG_PID=$!
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) ping -n "$((DUR+3))" "$SERVER" >&3 2>&1 & ;;
    *) LC_ALL=C ping -n -i 1 -c "$((DUR+3))" "$SERVER" >&3 2>&1 & ;;
  esac
  PING_PID=$!
  exec 3>&-
fi
# -R receives from the AP; -i 1 and --forceflush provide prompt one-second output.
# pipefail keeps an iperf error from being hidden by a successful timestamp writer.
if iperf3 -c "$SERVER" -p "$PORT" -R -t "$DUR" -i 1 --forceflush 2>&1 | stamp; then
  cleanup
  echo "# ended_epoch=$(date +%s.%N)"
  echo "# COMPLETE"
else
  status=$?
  echo "# ERROR: iperf3 failed ($status); retain this incomplete log"
  exit "$status"
fi
