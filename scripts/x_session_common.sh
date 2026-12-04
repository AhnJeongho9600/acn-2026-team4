#!/bin/bash
# Shared AP-only helpers for x1_session.sh / x2_session.sh.
# Temporarily replaces the AP's iperf3 listeners to retain timestamped raw output.
# Restores the listeners at cleanup; session scripts use the original logger/controller.
# Called with D, WLAN_IF, CLIENT_A_IP and CLIENT_B_IP set by the session script.
SERVER_PIDS=(); READER_PIDS=(); SERVER_DONE=(); RESTORE_PORTS=(); SERVER_PIPES=()
HTTP_PID=""

# Prefix each original output line with the AP's receive time (Unix seconds).
# These are output-capture timestamps, not packet-capture timestamps.
x_stamp() {
  while IFS= read -r line || [ -n "$line" ]; do
    printf '# epoch=%s\n%s\n' "$(date +%s.%N)" "$line"
  done
}

# Run one foreground test server per client: A on 5201, B on 5202.
# Named pipes let x_stamp record output while SERVER_PIDS tracks actual servers.
x_start_servers() {
  local port role existing pid pipe
  for role in A B; do
    port=5201; [ "$role" != B ] || port=5202
    existing=$(ss -H -ltnp "sport = :$port")
    if [ -n "$existing" ]; then
      mapfile -t old_pids < <(grep -oE 'pid=[0-9]+' <<< "$existing" | cut -d= -f2 | sort -u)
      [ "${#old_pids[@]}" = 1 ] || { echo "Cannot identify the server on $port"; return 1; }
      pid=${old_pids[0]}
      [ "$(cat "/proc/$pid/comm")" = iperf3 ] || { echo "Port $port belongs to another program"; return 1; }
      RESTORE_PORTS+=("$port")
      kill -TERM "$pid"
      for ((j=0; j<50; j++)); do
        [ -z "$(ss -H -ltn "sport = :$port")" ] && break
        sleep 0.1
      done
      [ -z "$(ss -H -ltn "sport = :$port")" ] || { echo "Port $port did not close"; return 1; }
    fi
    pipe="$D/iperf_server_$role.pipe"
    mkfifo "$pipe"; SERVER_PIPES+=("$pipe")
    x_stamp < "$pipe" > "$D/iperf_server_$role.txt" &
    READER_PIDS+=("$!")
    iperf3 -s -p "$port" -1 -i 1 --forceflush > "$pipe" 2>&1 &
    SERVER_PIDS+=("$!"); SERVER_DONE+=(0)
  done
  sleep 1
  for pid in "${SERVER_PIDS[@]}"; do kill -0 "$pid" || return 1; done
}

# Remember successful server exits; a failed test aborts the AP session.
x_check_servers() {
  local i
  for i in 0 1; do
    if [ "${SERVER_DONE[$i]}" = 0 ] && ! kill -0 "${SERVER_PIDS[$i]}" 2>/dev/null; then
      wait "${SERVER_PIDS[$i]}" || { echo "iperf3 server failed; inspect raw server log"; return 1; }
      SERVER_DONE[$i]=1
    fi
  done
}

# A connection message alone is insufficient: require interval data from both.
x_both_started() {
  local role
  for role in A B; do
    grep -Eq '\[[[:space:]]*[0-9]+\][[:space:]]+[0-9.]+-[[:space:]]*[0-9.]+[[:space:]]+sec' "$D/iperf_server_$role.txt" || return 1
  done
}

# Verify the existing 100 x 2 MiB files, then retain only this session's requests.
x_http_log() {
  local i f
  ss -ltn 'sport = :8080' | grep -q LISTEN || { echo "Start the AP HTTP server first"; return 1; }
  [ -f /tmp/http_server.log ] || { echo "Missing original HTTP server log"; return 1; }
  for ((i=1; i<=100; i++)); do
    f="/tmp/http_root/segments/seg_$(printf '%03d' "$i").bin"
    [ "$(stat -c%s "$f" 2>/dev/null)" = 2097152 ] || {
      echo "Generate files: sudo ./scripts/http_segments.sh 100 2097152"; return 1;
    }
  done
  tail -n 0 -F /tmp/http_server.log > "$D/http_server.log" &
  HTTP_PID=$!
  sleep 1
}

# Check the active queue layout and retain qdisc, AP-wide IP/TCP and socket logs.
# X-2 analysis uses their AP timestamps to inspect low-throughput intervals.
x_snapshot() {
  local ts q root_expected leaf_expected upstream_expected handle
  ts=$(date +%s.%N)
  q=$(tc -s qdisc show dev "$WLAN_IF") || return 1
  printf '=== EPOCH %s ===\n%s\n' "$ts" "$q" >> "$D/x_qdisc.txt"
  if [ "${ITEM:-}" = X-1 ]; then
    leaf_expected=pfifo_fast; upstream_expected=pfifo_fast
    if [ "$QDISC" = fq_codel ]; then
      if [ "$PLACEMENT" = above ]; then upstream_expected=fq_codel; else leaf_expected=fq_codel; fi
    fi
    root_expected=$leaf_expected; [ "$CTRL" != ctrl_on ] || root_expected=htb
    grep -Eq "^qdisc $root_expected .* root" <<< "$q" || { echo "Wrong WLAN root queue"; return 1; }
    if [ "$CTRL" = ctrl_on ]; then
      for handle in 10 20 30; do
        grep -Eq "^qdisc $leaf_expected .* parent 1:$handle([[:space:]]|$)" <<< "$q" || { echo "Wrong HTB leaf"; return 1; }
      done
    fi
    q=$(tc -s qdisc show dev "$IFB_IF") || return 1
    printf '=== EPOCH %s ===\n%s\n' "$ts" "$q" >> "$D/ifb_qdisc.txt"
    grep -Eq "^qdisc $upstream_expected .* root" <<< "$q" || { echo "Wrong IFB queue"; return 1; }
    tc filter show dev "$WLAN_IF" egress | grep -q "$IFB_IF" || { echo "Missing IFB redirect"; return 1; }
  else
    grep -Eq '^qdisc htb .* root' <<< "$q" || { echo "X-2 HTB queue missing"; return 1; }
  fi
  { printf '=== EPOCH %s ===\n' "$ts"; cat /proc/net/snmp; } >> "$D/network_counters.txt"
  { printf '=== EPOCH %s ===\n' "$ts"; ss -tin state established; } >> "$D/tcp_state.txt"
}

# Stop owned processes, drain timestamp readers and restore replaced listeners.
x_stop_servers() {
  local pid port pipe i
  for i in "${!SERVER_PIDS[@]}"; do
    if [ "${SERVER_DONE[$i]}" = 0 ]; then
      pid=${SERVER_PIDS[$i]}
      kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
    fi
  done
  for pid in "${READER_PIDS[@]}"; do wait "$pid" 2>/dev/null || true; done
  for pipe in "${SERVER_PIPES[@]}"; do rm -f -- "$pipe"; done
  if [ -n "$HTTP_PID" ]; then kill -TERM "$HTTP_PID" 2>/dev/null || true; wait "$HTTP_PID" 2>/dev/null || true; fi
  for port in "${RESTORE_PORTS[@]}"; do
    iperf3 -s -p "$port" -D || { echo "Failed to restore iperf3 port $port"; return 1; }
  done
}
