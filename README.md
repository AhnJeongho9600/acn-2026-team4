# ACN Team 4

## How to start/stop the AP

### Start the AP
To start AP, it's needed to know both AP interface and USB tethering interface, using `ip -br link` command.
Example output:
```bash

```

Then can editing `config/general.conf`:
- `WLAN_IF="wlp0s20f3"` replace with the AP interface
- `WAN_IF="usb0"` replace with the tethering interface

Additionnaly, can edit Client A/B MAC & IP addresses.

Finally, run `sudo ./config/start_ap.sh` to launch the AP.

### How to properly stop the AP

To properly stop AP (and restore back initial network configuration), just run `sudo ./config/stop_ap.sh`. It will revert all changes made by the start_ap.sh script.

## P-1 Measuring

Before launching measurement, on the Client (B for instance), follow theses two steps:
- **Step 1:** `nmcli -t -f SSID dev wifi list --rescan yes | grep -vc '^ACN-Team4-NEW$'` -> this will print the BSSs count
- **Step 2:** `iperf3 -c 192.168.50.1 -R -t 3600` -> Start downloading from server to generate traffic

To launch the measurement, we need two terminals on the AP laptop:
- **Terminal 1:** `sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_P-1_walk_r<round> 3600` -> start the automatic logging into the appropriate **logs/** subfolder
- **Terminal 2:** `./scripts/measure_p1.sh` -> get the live measurements (time, current rssi, 5s avg, 60s avg, tx bitrate and MCS)

Now, start walking away and look the values changing into Terminal 2.

To end measurements, close both processes on AP laptop by doing **^C** in Terminals 1 and 2.
By ending Terminal 1, it will print the computed **Busy (%)** under the `busy_pct=` message.
Also do **^C** on the client to end the download.

Finally, generate staircase graph by typing `python3 -B analysis/week1.py --plot report/P-1_staircase.png` .

## N-1 Forwarding Delay

Measure the forwarding delay of ICMP ping replies through the AP by capturing on both the upstream (WAN) and WLAN interfaces simultaneously.

### Idle condition (3 reps)

On the **AP** (1 terminal):
```bash
sudo ./scripts/measure_n1.sh idle <rep>
```

On **Client A**:
```bash
ping -i 0.1 -c 650 8.8.8.8 # (Linux)
ping -n 70 8.8.8.8 # (Windows)
```

### Download condition (3 reps)

On **Client A** (2 terminals):
```bash
# Terminal 1: start the download first
iperf3 -c 192.168.50.1 -p 5201 -R -t 100 | tee iperf3_A.txt # (Linux)
iperf3 -c 192.168.50.1 -p 5201 -R -t 100 > iperf3_A.txt # (Windows)
# Terminal 2: then ping
ping -i 0.1 -c 650 8.8.8.8 # (Linux)
ping -n 70 8.8.8.8 # (Windows)
```

On the **AP**:
```bash
sudo ./scripts/measure_n1.sh download <rep>
```

### Analysis

```bash
(TODO)
```

## N-2 MTU Reduction

Reduce the WLAN MTU and observe fragmentation vs Path MTU Discovery.

### Measuring (3 reps per MTU: 1500, 1280, and 576)

On the **AP**:
```bash
sudo ./scripts/measure_n2.sh 1500 <rep>
# or
sudo ./scripts/measure_n2.sh 1280 <rep> 65
# or
sudo ./scripts/measure_n2.sh 576 <rep> 65
```

When the script prints START, on **Client A** download from an external server (limit ~50 MB):
```bash
curl -o /dev/null https://sin1-sgp.speedtest.network.ovh.net/files/10Mb.dat > curl_A.txt 2>&1 # (Linux)
curl.exe -o NUL https://sin1-sgp.speedtest.network.ovh.net/files/10Mb.dat > curl_A.txt 2>&1 # (Windows)
```

Copy curl_A.txt into the session folder.
The script automatically restores MTU to its original value.

### Analysis

```bash
(TODO)
```

## T-1 Buffer Sizing

Measure RTT idle vs download with `pfifo_fast` and `fq_codel` to compute the buffer size.

### Measuring (3 reps per combination: 2 qdiscs × 2 conditions = 4 combos × 3 reps = 12 runs)

On the **AP**:
```bash
sudo ./scripts/measure_t1.sh pfifo_fast idle <rep>
sudo ./scripts/measure_t1.sh pfifo_fast download <rep>
sudo ./scripts/measure_t1.sh fq_codel idle <rep>
sudo ./scripts/measure_t1.sh fq_codel download <rep>
```

On **Client A** (2 terminals):
```bash
# Terminal 1: start the download first (only if download condition)
iperf3 -c 192.168.50.1 -p 5201 -R -t 100 | tee iperf3_A.txt # (Linux)
iperf3 -c 192.168.50.1 -p 5201 -R -t 100 > iperf3_A.txt # (Windows)
# Terminal 2: then ping
ping -i 0.1 -c 650 192.168.50.1 | tee ping_A.txt # (Linux)
ping -n 70 192.168.50.1 > ping_A.txt # (Windows)
```

Copy `ping_A.txt` (and `iperf3_A.txt` if download) into the session folder.

### Analysis

```bash
(TODO)
```

## T-3 Throughput and Airtime Fairness

Measure Jain's fairness index and airtime fairness with A+B concurrent TCP flows, controller off and on.

### Measuring (3 reps per combination: controller on & off = 3 x 2 = 6 runs)

On the **AP**:
```bash
sudo ./scripts/measure_t3.sh ctrl_on <rep>
sudo ./scripts/measure_t3.sh ctrl_off <rep>
```

On **Client A & B** (simultaneously):
```bash
# Start downloading togethers
iperf3 -c 192.168.50.1 -p 5201 -R -t 70 > iperf3_A.txt # (Client A, Windows)
iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt # (Client B, Linux)
```

Copy iperf3_A.txt from Client A and iperf3_B.txt from Client B into the session folder.

### Analysis

```bash
(TODO)
```

## X-1 / X-2 measurement and analysis

The commands below replace the old X-1/X-2 examples. Run from the repository root.
The existing `logger.sh`, `l2_controller.py`, AP setup, and N/T analysis are unchanged.
The added client wrapper retains raw iperf3/curl output, calibrates timestamps to
the AP clock, and uploads results into the active AP session folder. Keep the
local `client_logs/` copies too. On Windows use `python` instead of `python3`.

### Preparation

- AP: existing AP setup working; Python 3, iperf3, curl, iw, and iproute2 installed.
- Clients A/B: Python 3, curl, and iperf3 with `--forceflush` support on PATH.
  Copy `scripts/crosslayer_client.py` to both clients. Verify configured MAC/IPs.
- Keep port 8080 (existing HTTP server) and port 8765 (AP timestamp/result service)
  reachable from both clients. The scripts bind the latter to `AP_IP`.
- For plots/tests with plots: `sudo apt install python3-matplotlib` on Ubuntu.
- Generate the existing HTTP workload on the AP:

```bash
sudo bash scripts/http_segments.sh 100 2097152
```

This preserves the existing generator's exact size: 2,097,152 bytes per file
(2 MiB). Each client downloads all 100 files sequentially. Failed requests,
non-200 responses, and wrong-size bodies invalidate that run.

Before the first X-1 run, verify the IFB packet path on the Ubuntu AP:

```bash
sudo bash tests/test_x1_netns.sh
```

This uses temporary network namespaces/veth devices, checks all eight queue
configurations, and checks that redirected packets still pass through HTB.
It does not reconfigure the AP WLAN. It requires root and the repository's
existing controller file. If it fails, inspect its retained output before
collecting X-1 results. This Linux-only test has not been run on the actual AP.

### X-1: both queue placements, four combinations each

The original placement argument names are preserved. With controller ON:

| Argument | Packet path before Wi-Fi transmission |
| --- | --- |
| `above` (HTB above fq_codel) | WLAN egress hook -> IFB pfifo_fast -> WLAN HTB -> fq_codel leaves |
| `below` (HTB below fq_codel) | WLAN egress hook -> IFB fq_codel -> WLAN HTB -> pfifo_fast leaves |

`fq_codel` is classless, so HTB cannot be its child on one interface. The second
placement uses a separate upstream IFB queue, with an explicit reinjection bypass
filter. With controller OFF the WLAN HTB stage is omitted. With fq_codel OFF the
selected stage uses pfifo_fast. **All eight conditions use the same IFB hop**;
do not combine these measurements with earlier runs that did not use IFB.
Upstream fq_codel may have little backlog if downstream HTB holds the packets;
that is an experimental outcome to examine, not evidence that the paths are identical.
Queue setup failure aborts the run, and actual queues are checked during capture.
Implementation references: [tc-mirred](https://man7.org/linux/man-pages/man8/tc-mirred.8.html),
[tc-flower](https://man7.org/linux/man-pages/man8/tc-flower.8.html),
[Linux IFB reinjection](https://github.com/torvalds/linux/blob/v6.8/drivers/net/ifb.c).

Run every combination of `ctrl_off/ctrl_on`, `pfifo_fast/fq_codel`, and
`above/below`, with repetitions 1, 2, 3: **24 sessions**. Keep A/B positions fixed.
Example AP command for one session:

```bash
sudo bash scripts/x1_session.sh ctrl_on fq_codel above 1 900
# For the other placement, use below instead of above.
```

After START, run the following on A and B together:

```bash
# A
python3 scripts/crosslayer_client.py throughput A --duration 70
# B (separate computer)
python3 scripts/crosslayer_client.py throughput B --duration 70
```

A also records ping RTT during this phase. Once BOTH throughput commands finish,
start these together while the same AP session remains active:

```bash
# A
python3 scripts/crosslayer_client.py http A
# B (separate computer)
python3 scripts/crosslayer_client.py http B
```

Start the two HTTP commands within two seconds of each other (the analysis reports
the actual skew and rejects larger differences). This two-second limit is an
implementation tolerance, not a number specified in the assignment.
The script keeps queues, controller and logging active for the selected duration;
wait for normal completion. Choose a duration covering BOTH phases, including the
slower client's 100 downloads. `900` is an example, not a guaranteed upper bound.
If measurement overruns that duration, the run is invalid and must be repeated
with a larger value. The legacy default 85 seconds is retained; pass duration
explicitly for these measurements. No unlimited logger or DONE command is added.

Analyze a single session first, then the complete comparison:

```bash
python3 analysis/week2.py --x1 logs/ACTUAL_X1_SESSION_FOLDER
python3 analysis/week2.py --x1 logs --plot
```

Replace `ACTUAL_X1_SESSION_FOLDER` with the folder printed by the AP script.
Output goes to `analysis/out/X-1/` (override with `--output DIR`): per-run results,
mean/sample variance for each condition, and `x1_interactions.csv` comparing
`y11 - y10 - y01 + y00` for aggregate throughput (Mbit/s), loaded mean RTT (ms),
and each client's HTTP p95 completion time (ms). Variance has squared units.
P95 uses linear interpolation at index `(n-1)*0.95`. The full comparison requires
at least three valid repetitions in every condition; incomplete data are rejected.
If a repetition was rerun, its latest session is selected; a failed latest run
must be resolved, rather than silently replaced with an earlier success.

### X-2: same-position baselines, then the full 30-minute run

Copy `positions.example.txt` to `positions.txt`. Replace the six example IDs with
the actual floor-plan IDs for B: initial position followed by five planned moves.
These IDs are labels, not distances. Record their actual physical locations in
the existing placement documentation. A remains at the same position throughout.

For EACH position, put B there and measure three baseline repetitions with the
controller ON. Example AP command (replace P1 and repetition as needed):

```bash
sudo bash scripts/x2_session.sh --baseline P1 1 90
```

After START, start both clients within ten seconds:

```bash
# A
python3 scripts/crosslayer_client.py throughput A --duration 75
# B
python3 scripts/crosslayer_client.py throughput B --duration 75
```

The AP records a common 60-second window after both clients begin. Keep the same
AP/client settings and positions for the baselines and long run. Create
`logs/baselines.csv` with header `position,folder` and one row per repetition.
The folder is relative to the CSV directory (or an absolute path), for example:

```csv
position,folder
P1,2026-12-04_1400_X-2_baseline_P1_r1
P1,2026-12-04_1402_X-2_baseline_P1_r2
P1,2026-12-04_1404_X-2_baseline_P1_r3
```

These folder names are examples; use actual folders and add all six positions.
Then put B at the FIRST position and run on AP:

```bash
sudo bash scripts/x2_session.sh 1860 positions.txt
```

After START, start both clients within twenty seconds:

```bash
# A
python3 scripts/crosslayer_client.py throughput A --duration 1830
# B
python3 scripts/crosslayer_client.py throughput B --duration 1830
```

The common 1800-second window starts after BOTH clients begin; reminders are
relative to that window. Every five minutes move B to the next planned position.
After B actually arrives, record the actual arrival from a second AP terminal:

```bash
python3 scripts/crosslayer_server.py mark P2
# Next moves: P3, P4, P5, P6 (or your actual position IDs).
```

Do not substitute planned times for actual arrivals. Wait for normal completion,
then analyze (replace the session folder):

```bash
python3 analysis/week2.py --x2 logs/ACTUAL_X2_SESSION_FOLDER --baselines logs/baselines.csv --plot
```

`analysis/out/X-2/` contains 1800 one-second aggregate-throughput bins, baseline
means/variances, detected intervals at **<=80% of the same-position baseline**,
movement timing deviations, and raw file/line references for layer indicators.
`x2_anomalies.csv` is written when anomalies exist; the JSON always contains the
anomaly list. Missing throughput, baseline, or logger coverage is an error, not
zero throughput. Movement-crossing bins are retained and flagged.

Inspect RSSI/rate, retransmissions, queue drops, IP counters and TCP evidence to
explain anomalies. Candidate layer labels are correlations, not automatic causal
conclusions; AP-wide IP/TCP counters may include traffic outside the test flow.
The reports still need your interpretation and comparison with predictions.

Client monotonic timestamps are calibrated to the AP before and after each phase.
Iperf interval alignment is estimated from force-flushed output arrival times;
it is not packet-level timestamping. Calibration RTT/uncertainty is retained.
The timestamp/result service adds a small amount of control traffic consistently
across conditions. Preserve `session.json`, client JSON/raw text, `window.json`,
`moves.txt`, `crosslayer.jsonl`, and all existing logger/controller files.

## A-1 DNS Response Time and TTL

Use the Ubuntu client for this experiment. Keep its position unchanged.
Connect it to the AP and install dig if necessary:

```bash
sudo apt install dnsutils
```

Measure three conditions:
- Cache hit: repeat the same domain after warming the AP cache.
- Cache miss: query a different real domain each time.
- Cache disabled: repeat the same domain with cache-size=0.

For each condition, collect at least 100 valid responses over at least
60 seconds and repeat three times. Save full dig output, not only averages.

### AP setup for each condition

In `config/dnsmasq.conf`, set:

```text
cache-size=1000
```

Use this for cache-hit and cache-miss measurements. Remove any experimental
`min-cache-ttl` setting for these initial measurements.

For cache-disabled measurements, change it to:

```text
cache-size=0
```

Keep only one active cache-size line. Apply the configuration:

```bash
sudo bash config/start_ap.sh
```

Reconnect the client if necessary. Restart before each repetition to clear
the AP cache. This clears the AP cache, not the upstream DNS server's cache.

In another AP terminal, start the existing logger. Replace the condition
and repetition in the folder name:

```bash
sudo bash scripts/logger.sh logs/A-1_hit_r1 180
```

Choose a logging duration that covers the entire measurement. Use a fresh
session folder for every run. Also retain dnsmasq query logs to distinguish
cached answers from forwarded queries:

```bash
sudo journalctl -f _COMM=dnsmasq > logs/A-1_hit_r1/dnsmasq_queries.txt
```

Stop this journal capture with Ctrl-C after the measurement.

### Cache hit — Ubuntu client

Choose a real domain whose returned A-record TTL is long enough to cover
the measurement. `example.com` below is an example; inspect its current TTL.

```bash
AP=192.168.50.1
DOMAIN=example.com
RUN=A-1_hit_r1
mkdir -p "client_logs/$RUN"

# Warm the cache; do not include this query in the hit statistics.
dig @"$AP" "$DOMAIN" A > "client_logs/$RUN/warmup.txt"

for i in $(seq 1 100); do
  {
    echo "# sample=$i time=$(date --iso-8601=ns)"
    dig @"$AP" "$DOMAIN" A +tries=1 +time=3
  } >> "client_logs/$RUN/dig.txt"
  sleep 1
done
```

Check the AP query log: measured answers should be cache hits.
If the record expires during the run, choose a suitable domain and repeat.

### Cache miss — Ubuntu client

Prepare `domains.txt` with at least 100 distinct real domain names,
one per line, each with a valid A answer. Do not use invented names or
NXDOMAIN responses. Validate the list before restarting the AP.

After the AP restart, do not pre-query this list through the AP.

```bash
AP=192.168.50.1
RUN=A-1_miss_r1
mkdir -p "client_logs/$RUN"

head -n 100 domains.txt | while IFS= read -r domain; do
  {
    echo "# domain=$domain time=$(date --iso-8601=ns)"
    dig @"$AP" "$domain" A +tries=1 +time=3
  } >> "client_logs/$RUN/dig.txt"
  sleep 1
done
```

Retain the domain list. Confirm that the measured requests were forwarded
rather than answered from the AP cache. Avoid domains sharing cached
CNAME targets when constructing the list.

### Cache disabled — Ubuntu client

On the AP, set `cache-size=0`, restart the AP, and start a new logger session.

Run the cache-hit client command again with:

```bash
RUN=A-1_disabled_r1
```

Repeat the same domain 100 times. Do not change cache settings during a run.
Repeat all three conditions with repetition numbers 1, 2, and 3.

### TTL experiment

Use a real domain and identify its authoritative DNS server:

```bash
dig +trace YOUR_DOMAIN A
```

Replace the placeholders below with the actual domain and authoritative
server IP. Save the full output and confirm the authoritative reply has
the `aa` flag:

```bash
dig @AUTHORITATIVE_IP YOUR_DOMAIN A +norecurse > ttl_authoritative.txt
dig @192.168.50.1 YOUR_DOMAIN A > ttl_ap_default.txt
```

Then enable caching and add one `min-cache-ttl` line to
`config/dnsmasq.conf`, for example:

```text
cache-size=1000
min-cache-ttl=600
```

The value is in seconds. Choose a domain whose authoritative TTL is below
the selected minimum if testing TTL extension.

Restart the AP. Record both the first forwarded answer and subsequent
cached answers:

```bash
dig @192.168.50.1 YOUR_DOMAIN A > ttl_ap_first.txt
sleep 2
dig @192.168.50.1 YOUR_DOMAIN A > ttl_ap_cached.txt
```

Compare the TTL of the same record in each answer. Record the configured
minimum, authoritative TTL, returned TTLs, and elapsed time.

Restore the original cache settings and remove the experimental
min-cache-ttl line after the experiment. Restart the AP again.

### Results

Copy each client's raw files into the corresponding AP session folder.

Check every query's status and answer. Retain failures, but do not treat
timeouts, SERVFAIL, or NXDOMAIN as valid successful-response measurements.
Repeat incomplete runs until each condition has at least 100 valid samples.

Extract Query time in milliseconds:

```bash
awk '/Query time:/{print $4}' dig.txt > dns_times_ms.txt
```

Plot the response-time distribution for each condition. Report the mean
and sample variance, including variation across the three repetitions.
Keep the authoritative and AP TTL outputs as evidence.


## A-2 HTTP Segment Completion Time

Use the existing scripts:
- `scripts/http_segments.sh`: generate the files on the AP.
- `scripts/http_fetch.sh`: download the files sequentially on each client.
- `scripts/l2_session.sh`: run the existing logger and optional controller.

A stays within 1 m of the AP. B stays at the selected far position.
Keep the same devices and positions for controller OFF and ON.

The existing HTTP script requires Bash and curl. On a Windows client,
use Git Bash; these Bash commands do not run directly in PowerShell.

### Prepare the files — AP

Start the AP normally, then generate the segments:

```bash
sudo bash scripts/http_segments.sh 100 2097152
```

This preserves the existing generator's exact file size:
2,097,152 bytes per segment (2 MiB). Record this size in the report.

### Controller OFF — AP

Reuse the existing L-2 session wrapper:

```bash
sudo bash scripts/l2_session.sh off 1 900
```

The wrapper prints an iperf3 instruction because it was written for L-2.
For A-2, run the HTTP commands below instead; do not start iperf3.

The output folder still contains `L-2` in its name. Identify this run as
A-2 in the measurement log, and copy the HTTP results into that folder.

### Start BOTH clients together

Client A:

```bash
bash scripts/http_fetch.sh 100 192.168.50.1:8080 > http_A.txt
echo "Exit status: $?"
```

Client B:

```bash
bash scripts/http_fetch.sh 100 192.168.50.1:8080 > http_B.txt
echo "Exit status: $?"
```

Each client downloads all 100 segments sequentially. Coordinate the start
and record actual start/end times. Each command must finish with exit
status 0 and produce 100 successful segment measurements.

Keep the AP session active until BOTH clients finish. `900` is an example
duration; use a longer duration if necessary. If the AP session ends during
the downloads, repeat the run with sufficient time.

### Controller ON — AP

Repeat with:

```bash
sudo bash scripts/l2_session.sh on 1 900
```

Run the same HTTP commands on both clients together.

Repeat OFF and ON with repetition numbers 1, 2, and 3:
two conditions × three repetitions = six runs.

### Results

Copy `http_A.txt` and `http_B.txt` into each AP session folder.
Retain the logger/controller output and record the measurement conditions.

The HTTP log format is:

```text
segment_number completion_time_ms
```

For each client and each repetition, calculate the 95th percentile from
all 100 successful completion times. For example, use Excel
`PERCENTILE.INC(range, 0.95)`. Then report the mean and sample variance
of the three per-run p95 values for each client and controller condition.

Do not pool A and B or combine controller OFF and ON into one percentile.
Do not include incomplete runs.

The existing script measures elapsed time around the curl process, so
its values include process-launch overhead. State this timing method
when reporting the results.

There is currently no standalone `--a1` or `--a2` analysis option in
`analysis/week2.py`; the calculations above must be performed separately.

The first command tests analysis and the capture protocol using synthetic data;
the second checks real Linux queue forwarding in isolated namespaces. Neither
replaces checking the actual Wi-Fi AP, driver, and client setup before measurement.
