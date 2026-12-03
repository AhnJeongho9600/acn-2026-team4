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

## A-1 DNS Response Time and TTL

Use the Ubuntu client with `dig` installed (`sudo apt install dnsutils`).
For cache miss, prepare `domains.txt`: 100 distinct real domains with valid A
records, one per line. Keep the same client position for every condition.

After uploading the new scripts, run once on the AP:
```bash
chmod +x scripts/measure_a1.sh scripts/measure_a2.sh scripts/dns_fetch.sh
```

### Measuring (3 reps per condition)

On the **AP**, with the normal AP already running:
```bash
sudo ./scripts/measure_a1.sh hit <rep> 180
sudo ./scripts/measure_a1.sh miss <rep> 180
sudo ./scripts/measure_a1.sh disabled <rep> 180
```

Run one condition at a time. After START, run the matching command on the
**Ubuntu client** (replace `example.com` with a suitable real domain):
```bash
bash scripts/dns_fetch.sh hit example.com | tee dns_client.txt
bash scripts/dns_fetch.sh miss domains.txt | tee dns_client.txt
bash scripts/dns_fetch.sh disabled example.com | tee dns_client.txt
```

The client makes 100 queries, one second apart, retaining full dig replies.
Hit mode warms the cache first; choose a domain whose TTL covers the run.
The AP records the actual cached/forwarded answers and restores the original
dnsmasq configuration when the session ends. Both scripts must finish normally.
Copy `dns_client.txt` into the AP session folder before starting the next run.

For **TTL**, identify the actual authoritative server with `dig +trace DOMAIN A`.
Then repeat with a chosen minimum TTL (600 seconds below):
```bash
# AP
sudo ./scripts/measure_a1.sh ttl <rep> 180 600
# Ubuntu client: replace DOMAIN and AUTHORITATIVE_IP
bash scripts/dns_fetch.sh ttl DOMAIN 192.168.50.1 AUTHORITATIVE_IP | tee dns_client.txt
```

This records the authoritative reply, first AP reply and cached replies.
Choose a domain with a shorter authoritative TTL to observe extension.
Use a longer AP duration if the client cannot finish within 180 seconds.

### Analysis

```bash
python3 analysis/week3.py --a1 logs/<session_folder>
```

Outputs: DNS samples, mean/sample variance, CDF and (for TTL) record-by-record
TTL comparisons. Failed queries, expired hit-cache runs and incomplete logs
are rejected. Preserve all original logs.

## A-2 HTTP Segment Completion Time

A stays within 1 m of the AP; B stays at the selected far position.
Prepare the existing HTTP files once on the AP:
```bash
sudo ./scripts/http_segments.sh 100 2097152
```

The exact existing file size is 2,097,152 bytes (2 MiB); record it in the report.

### Measuring (3 reps per condition)

On the **AP**:
```bash
sudo ./scripts/measure_a2.sh ctrl_off <rep> 900
sudo ./scripts/measure_a2.sh ctrl_on <rep> 900
```

After START, run on **A and B simultaneously** (Linux Bash / Windows Git Bash):
```bash
# Client A
bash scripts/http_fetch.sh 100 192.168.50.1:8080 | tee http_A.txt
# Client B
bash scripts/http_fetch.sh 100 192.168.50.1:8080 | tee http_B.txt
```

Each client downloads 100 files sequentially. Do not run iperf3 for A-2.
Keep the AP session running until both clients finish; increase 900 if needed.
Both client logs must end with `# COMPLETE`. Copy them into the AP session folder.

### Analysis

```bash
python3 analysis/week3.py --a2 logs/<session_folder>
# After all A-1/A-2 repetitions, generate the combined results and DNS plot:
python3 analysis/week3.py --logs logs --plot
```

Outputs: each client's HTTP p95 and the mean/sample variance across repetitions
in `analysis/out/week3/`. Analysis uses curl's request-to-completion duration
and checks the AP access log for concurrent starts and session coverage.
The two-second start tolerance reflects access-log resolution; coordinate starts.
Plotting requires matplotlib (`sudo apt install python3-matplotlib`).

## X-1 Cross-layer Interaction

Generate HTTP files as shown under A-2. All eight conditions use the same IFB
path: `above` puts fq_codel under WLAN HTB; `below` puts it before HTB on IFB.

### Measuring (3 reps per combination)

On the **AP**:
```bash
sudo ./scripts/x1_session.sh ctrl_off pfifo_fast above <rep> 900
sudo ./scripts/x1_session.sh ctrl_on  pfifo_fast above <rep> 900
sudo ./scripts/x1_session.sh ctrl_off fq_codel   above <rep> 900
sudo ./scripts/x1_session.sh ctrl_on  fq_codel   above <rep> 900
```

Repeat all four with `below` instead of `above`: 2 placements × 4 conditions × 3 reps.
Keep A/B positions fixed. Do not mix earlier no-IFB runs into this comparison.

After START, run on **A and B simultaneously**:
```bash
# Client A
python3 scripts/crosslayer_client.py throughput A --duration 70
# Client B
python3 scripts/crosslayer_client.py throughput B --duration 70
```

When BOTH finish, start HTTP measurements together in the same AP session:
```bash
# Client A
python3 scripts/crosslayer_client.py http A
# Client B
python3 scripts/crosslayer_client.py http B
```

Windows: use `python` instead of `python3`. Copy the client script to both devices;
Python 3, iperf3 and curl must be available. Start HTTP within two seconds.
Results upload automatically to the AP; retain local `client_logs/` copies.
Choose an AP duration covering both phases. Overruns/failed downloads are invalid.

### Analysis

```bash
python3 analysis/week2.py --x1 logs/<session_folder>
# Full comparison after all repetitions:
python3 analysis/week2.py --x1 logs --plot
```

Outputs: aggregate throughput, loaded RTT, A/B HTTP p95, repeated-run statistics
and combined-effect comparison in `analysis/out/X-1/`.
Queue setup must be verified on the actual Ubuntu AP before collecting results.

## X-2 Long-run Measurement

Create `positions.txt` in the repository root with six actual B position IDs,
one per line: initial position followed by five moves. Keep A fixed.

### Baselines (60 seconds × 3 reps per position)

Put B at each position. On the **AP**:
```bash
sudo ./scripts/x2_session.sh --baseline <position_id> <rep> 90
```

After START, run on **A and B within ten seconds**:
```bash
# Client A
python3 scripts/crosslayer_client.py throughput A --duration 75
# Client B
python3 scripts/crosslayer_client.py throughput B --duration 75
```

Create `logs/baselines.csv` with header `position,folder` and one row per baseline
run. Folder paths are relative to that CSV, or absolute. Use actual session names.

### Measuring (one 30-minute run)

Put B at the first position. On the **AP**:
```bash
sudo ./scripts/x2_session.sh 1860 positions.txt
```

After START, run on **A and B within twenty seconds**:
```bash
# Client A
python3 scripts/crosslayer_client.py throughput A --duration 1830
# Client B
python3 scripts/crosslayer_client.py throughput B --duration 1830
```

The common 30-minute window starts after both clients begin. At each five-minute
reminder, move B; after actual arrival, record its position in another AP terminal:
```bash
python3 scripts/crosslayer_server.py mark <position_id>
```

Windows: use `python` instead of `python3`. Client logs upload automatically.
Wait for normal completion; retain raw logs and actual movement records.

### Analysis

```bash
python3 analysis/week2.py --x2 logs/<session_folder> --baselines logs/baselines.csv --plot
```

Outputs: the full 1800-second series, same-position baselines, intervals at or below
80% of baseline, and raw-log references in `analysis/out/X-2/`.
Use the evidence to explain the cause; automatic layer indicators are not causal proof.
