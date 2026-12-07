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
python3 analysis/week2.py --logs logs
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
python3 analysis/week2.py --logs logs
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
python3 analysis/week2.py --logs logs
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
python3 analysis/week2.py --t3 logs/<session_folder>
python3 analysis/week2.py --logs logs # Summary after all repetitions
```

## A-1 DNS Response Time and TTL

Use **Client B (Ubuntu)** for all A-1 conditions; only the AP and Client B participate.
Connect B to the AP Wi-Fi and install `dig` on B (`sudo apt install dnsutils`).
For cache miss, prepare `domains.txt` on B with 100 distinct real domains that return A records.

### Measuring (3 reps per condition)

On the **AP**, with the normal AP already running:
```bash
sudo ./scripts/measure_a1.sh hit <rep> 180
sudo ./scripts/measure_a1.sh miss <rep> 180
sudo ./scripts/measure_a1.sh disabled <rep> 180
sudo ./scripts/measure_a1.sh ttl <rep> 180 600
```

After START, run the matching command on **Client B (Ubuntu)**, one condition at a time:
```bash
bash scripts/dns_fetch.sh hit DOMAIN | tee dns_client.txt
bash scripts/dns_fetch.sh miss domains.txt | tee dns_client.txt
bash scripts/dns_fetch.sh disabled DOMAIN | tee dns_client.txt
bash scripts/dns_fetch.sh ttl DOMAIN 192.168.50.1 AUTHORITATIVE_IP | tee dns_client.txt
```

Replace DOMAIN with a real domain; for hit, its TTL must cover the run.
For TTL, find its authoritative server with `dig +trace DOMAIN A`; 600 is the chosen minimum TTL.
The script records 100 queries, one second apart, plus the required warmup/authoritative reply.
Copy `dns_client.txt` **from Client B to the AP session folder** before the next repetition.
The AP restores its original DNS configuration after each run.

### Analysis

On the **AP**, after copying B's log:
```bash
python3 analysis/week3.py --a1 logs/<session_folder>
```

Use `DNS median` from the repeated-run summary for the results sheet; times are in ms.

## A-2 HTTP Segment Completion Time

A remains next to the AP; B remains at the far position. Generate files once on the AP:
```bash
sudo ./scripts/http_segments.sh 100 2097152
```

### Measuring (3 reps per condition)

On the **AP**:
```bash
sudo ./scripts/measure_a2.sh ctrl_off <rep> 900
sudo ./scripts/measure_a2.sh ctrl_on <rep> 900
```

After START, run on **A and B simultaneously** (Ubuntu Bash / Windows Git Bash):
```bash
bash scripts/http_fetch.sh 100 192.168.50.1:8080 | tee http_A.txt # Client A
bash scripts/http_fetch.sh 100 192.168.50.1:8080 | tee http_B.txt # Client B
```

Each client downloads 100 files sequentially. Both logs must end with `# COMPLETE`.
Copy `http_A.txt` and `http_B.txt` into the AP session folder.
Keep the AP session active until both finish; increase 900 if needed.
The existing files contain 2,097,152 bytes (2 MiB); record that exact size.

### Analysis

```bash
python3 analysis/week3.py --a2 logs/<session_folder>
python3 analysis/week3.py --logs logs --plot # Summary after all A-1/A-2 repetitions
```

## X-1 Cross-layer Interaction

Keep the normal AP running and the same A/B positions. The AP script prepares the HTTP files.
`under`: fq_codel under HTB (as the HTB leaves); `above`: fq_codel above HTB (on an IFB in front of HTB).
The placement only matters when the controller (HTB) and fq_codel are both on, so it is given only for those runs.

### Measuring (5 conditions × 3 reps = 15 runs)

On the **AP**:
```bash
sudo ./scripts/measure_x1.sh ctrl_off fq_codel_off   <rep> 900
sudo ./scripts/measure_x1.sh ctrl_on  fq_codel_off   <rep> 900
sudo ./scripts/measure_x1.sh ctrl_off fq_codel_under <rep> 900
sudo ./scripts/measure_x1.sh ctrl_on  fq_codel_under <rep> 900
sudo ./scripts/measure_x1.sh ctrl_on  fq_codel_above <rep> 900
```

The interaction (joint effect vs. sum of single effects) is computed for each placement from the first three conditions plus the `under` or `above` run.
After START, run on **A and B simultaneously** (Ubuntu Bash / Windows Git Bash):
```bash
bash scripts/measure_x1_client.sh A 70 # Client A
bash scripts/measure_x1_client.sh B 70 # Client B; also saves ping_B.txt
```

The client script runs iperf, ping (B), and HTTP together. Logs are saved in the client's home folder.
After BOTH clients finish and both HTTP logs end with `# COMPLETE`, press Enter on the AP.
Copy `iperf3_A.txt`, `iperf3_B.txt`, `ping_B.txt`, `http_times_A.txt` and `http_times_B.txt` into the AP folder.
Both HTTP downloads must finish before 900 seconds; increase it if needed. Only `above` uses IFB.
Do not combine these runs with earlier sessions that measured HTTP after iperf.

### Analysis

```bash
python3 -B analysis/week2.py --x1 logs/<session_folder>
python3 -B analysis/week2.py --x1 logs --plot # Full comparison after all repetitions (prints under - above RTT)
```

The summary includes mean/variance, joint/baseline throughput ratios and interaction effects.
These client logs have no absolute X-1 timestamps or saved HTTP byte counts; the output records this limit.

## X-2 Long-run Measurement

Choose two actual B positions, P1 and P2, and alternate every five minutes.
Keep A fixed. Use Ubuntu Bash / Windows Git Bash for the client commands.

### Baselines (60 seconds × 3 reps per position)

Measure P1 three times and P2 three times (six baseline runs total).
Put B at the matching position. On the **AP**, then on **A and B together**:
```bash
sudo ./scripts/measure_x2.sh baseline <P1_or_P2> <rep> 90 # AP
bash scripts/measure_x2_client.sh A 75 # Client A
bash scripts/measure_x2_client.sh B 75 # Client B
```

Copy both iperf logs and `ping_B.txt` from the clients' home folders into each AP folder.
Save the BSS count in `bsss.txt`, as for the earlier measurements.
Analysis uses a common 60-second window and reuses the P1/P2 baselines for later visits.

### Measuring (one 30-minute run)

Put B at P1. On the **AP**, then on **A and B together**:
```bash
sudo ./scripts/measure_x2.sh longrun P1,P2,P1,P2,P1,P2 1860 # AP
bash scripts/measure_x2_client.sh A 1830 # Client A
bash scripts/measure_x2_client.sh B 1830 # Client B
```

Start both clients within ten seconds for baselines, twenty seconds for the long run.
At each five-minute reminder, move B and press Enter in the **AP measurement terminal after arrival**.
The script records the actual arrival time in `moves.txt`; the initial P1 entry is automatic.
After normal completion, copy both iperf logs, `ping_B.txt` and `bsss.txt` into the AP folder.

### Analysis

```bash
python3 analysis/week2.py --x2 logs/<session_folder> --plot
```

Analysis finds matching baseline folders from the same date. To select them explicitly, add
`--baselines logs/baselines.csv` (header `position,folder`, one row per baseline; paths relative to that CSV).
Plots require matplotlib. Analysis checks all 1800 seconds and groups consecutive seconds below 80% of the position baseline.
Client launch times assume aligned clocks; startup uncertainty and missing IP counters are noted in the output.
