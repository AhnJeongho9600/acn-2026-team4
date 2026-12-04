#!/bin/bash
# A-1 client, in the same style as http_fetch.sh. Run on Client B (Ubuntu + dig); no sudo.
# Usage: ./scripts/dns_fetch.sh <hit|disabled> <domain> [server]
#        ./scripts/dns_fetch.sh miss <domains.txt> [server]
#        ./scripts/dns_fetch.sh ttl <domain> [server] <authoritative_ip>
# Save dns_client.txt on B, then copy it from B to the AP session folder.
# Retain every full dig response. Failed/partial runs do not get COMPLETE.
set -e
export LC_ALL=C
MODE=${1:-}; INPUT=${2:-}; SERVER=${3:-192.168.50.1}; AUTH=${4:-}
[[ "$MODE" =~ ^(hit|miss|disabled|ttl)$ ]] && [ -n "$INPUT" ] || {
  echo "Usage: $0 <hit|miss|disabled|ttl> <domain|domains.txt> [server] [authoritative_ip]"; exit 1;
}
command -v dig >/dev/null || { echo "Install dnsutils on Client B (Ubuntu)."; exit 1; }
# Bind queries to B's AP-facing address so dnsmasq logs can identify this client.
CLIENT_IP=$(ip -4 route get "$SERVER" | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}')
[ -n "$CLIENT_IP" ] || { echo "No IPv4 route to the AP."; exit 1; }
DOMAINS=()
if [ "$MODE" = miss ]; then
  # Normalize names and require 100 distinct entries; real answers are checked below.
  [ -f "$INPUT" ] || { echo "Provide 100 distinct real domains, one per line."; exit 1; }
  mapfile -t DOMAINS < <(sed 's/\r$//;s/[[:space:]]*#.*//;s/^[[:space:]]*//;s/[[:space:]]*$//;/^$/d' "$INPUT" | head -100 | tr '[:upper:]' '[:lower:]' | sed 's/\.$//')
  [ "${#DOMAINS[@]}" = 100 ] && [ "$(printf '%s\n' "${DOMAINS[@]}" | sort -u | wc -l)" = 100 ] || {
    echo "Need 100 distinct domain names; duplicate/short lists are invalid."; exit 1;
  }
else
  for ((i=0; i<100; i++)); do DOMAINS+=("${INPUT,,}"); done
fi
for domain in "${DOMAINS[@]}"; do
  [[ "$domain" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*\.[a-zA-Z0-9.-]+\.?$ ]] || { echo "Invalid domain: $domain"; exit 1; }
done
echo "# condition=$MODE client_ip=$CLIENT_IP server=$SERVER count=100"
# Retain each full dig reply; reject failed/no-A replies and non-authoritative TTL references.
query() {
  local label=$1 domain=$2 server=$3 flags=${4:-} answer status
  echo "# BEGIN $label domain=$domain epoch=$(date +%s.%N)"
  if answer=$(dig -b "$CLIENT_IP" @"$server" "$domain" A +tries=1 +time=3 $flags 2>&1); then status=0; else status=$?; fi
  printf '%s\n' "$answer"
  echo "# END $label status=$status epoch=$(date +%s.%N)"
  if [ "$status" != 0 ] || ! grep -q 'status: NOERROR,' <<< "$answer" ||
     ! grep -Eq '^[^;[:space:]][^[:space:]]*[[:space:]]+[0-9]+[[:space:]]+IN[[:space:]]+A[[:space:]]' <<< "$answer"; then
    echo "# ERROR: failed/no-A DNS reply. Retain this incomplete run and repeat."; exit 1
  fi
  if [ "$label" = authority ] && ! grep -Eq 'flags:([^;]*[[:space:]])aa([[:space:]]|;)' <<< "$answer"; then
    echo "# ERROR: the server did not return an authoritative answer (aa)."; exit 1
  fi
}
# Read the authoritative TTL directly, without requesting recursive resolution.
if [ "$MODE" = ttl ]; then
  [ -n "$AUTH" ] || { echo "Provide the actual authoritative server IP."; exit 1; }
  query authority "${DOMAINS[0]}" "$AUTH" +norecurse
fi
# Fill the AP cache once; this warmup is excluded from the 100 timing samples.
if [[ "$MODE" = hit || "$MODE" = ttl ]]; then
  query warmup "${DOMAINS[0]}" "$SERVER"
fi
# Spacing keeps the measurement over 60 s; use dig's Query time, not shell time.
echo "# measurement_start=$(date +%s.%N)"
for ((i=0; i<100; i++)); do
  query "$((i+1))" "${DOMAINS[$i]}" "$SERVER"
  sleep 1
done
echo "# measurement_end=$(date +%s.%N)"
echo "# COMPLETE"
