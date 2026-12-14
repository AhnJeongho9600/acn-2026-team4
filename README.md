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

### Demo: AP, controller and logger

From the repository root, start all three with one command (900 seconds):
```bash
sudo bash -c './config/start_ap.sh && ./scripts/l2_session.sh on 1 900'
```

After START, connect A and B and run the client commands for the chosen experiment.
Before changing conditions, stop the demo session with Ctrl-C. The AP remains running.
Move the printed demo session folder into `logs/demo/` so analysis does not use it as an L-2 repetition:
```bash
mkdir -p logs/demo
mv logs/<demo_session_folder> logs/demo/
```

### Clients and positions

- **A:** Brendan's Asus Vivobook (Windows), next to the AP, within 1 m.
- **B:** Samsung laptop (Ubuntu), MAC `10:63:c8:c1:5a:81`.
- **A-1:** B queries the AP. Keep B at the same position for all DNS conditions.
- **A-2 / X-1:** A and B download concurrently. Keep A near and B far across conditions. X-1 RTT is measured by B.

For the far position, target B's PHY bitrate at most one quarter of A's; if unavailable,
use the farthest accessible position and record the actual ratio.

### How to properly stop the AP

To properly stop AP (and restore back initial network configuration), just run `sudo ./config/stop_ap.sh`. It will revert all changes made by the start_ap.sh script.
## P-1 Rate Adaptation

Measure B's PHY bitrate while moving it away from the AP in approximately 5 dB RSSI steps.
Use Client B (Ubuntu), with the normal AP already running and Client A idle.
Stop any running controller session before starting.

Before each P-1, L-1 or L-2 run, count neighboring BSSs on **Client B**:
```bash
nmcli -t -f SSID dev wifi list --rescan yes | grep -vc '^ACN-Team4-NEW$' | tee bsss.txt
```

Run the scan before starting traffic. Copy `bsss.txt` into the matching AP session folder.
For each session, record the time, condition, devices, positions, Busy (%) and BSS count in `logs/1_measurement_log.xlsx`.

### Measuring (3 reps)

Put **B next to the AP**, within 1 m.

On the **AP**, use two terminals:
```bash
# Terminal 1: remove any leftover controller queue and start logging
source config/general.conf
sudo tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_P-1_walk_r<rep> 3600

# Terminal 2: display B's RSSI, average RSSI and tx bitrate
sudo ./scripts/measure_p1.sh
```

On **Client B (Ubuntu)**:
```bash
iperf3 -c 192.168.50.1 -p 5202 -R -t 3600 | tee iperf3_B.txt
```

Keep B next to the AP for the first 120 seconds of active download.
Then move B away, stopping whenever RSSI decreases by approximately 5 dB.
Remain at each position for at least 60 seconds while downloading.

At the end of the walk, press Ctrl-C in both AP terminals and on B.
The logger prints the Busy (%) summary when it stops.
Copy `iperf3_B.txt` and `bsss.txt` into the AP session folder.
Return B to the starting position before the next repetition.

### Analysis

```bash
python3 -B analysis/week1.py --logs logs --plot report/P-1_staircase.png
```

The output reports the RSSI at which bitrate falls to half its initial value.
The graph shows the RSSI–bitrate staircase.

## L-1 Performance Anomaly

Compare A alone, B alone, and A+B downloading concurrently.
Keep A within 1 m of the AP and B at the fixed far position throughout.
Keep the controller stopped; the non-downloading client remains idle.

### Measuring (3 conditions × 3 reps = 9 runs)

On the **AP**, remove any leftover controller queue:
```bash
source config/general.conf
sudo tc qdisc del dev "$WLAN_IF" root 2>/dev/null || true
```

Start the logger with one matching command per run:
```bash
sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_L-1_A_alone_r<rep> 85
sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_L-1_B_alone_r<rep> 85
sudo ./scripts/logger.sh logs/$(date +%Y-%m-%d_%H%M)_L-1_AB_r<rep> 85
```

Once the logger is running, start the matching client command within 10 seconds:
- `A_alone`: run only A's command.
- `B_alone`: run only B's command.
- `AB`: start A and B together.

On **Client A (Windows Command Prompt)**:
```bash
iperf3 -c 192.168.50.1 -p 5201 -R -t 70 > iperf3_A.txt
```

On **Client B (Ubuntu)**:
```bash
iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
```

Wait for the download and AP logger to finish.
Copy the participating client's iperf log, or both logs for `AB`, into the matching AP session folder.
Copy these files before starting the next run, which overwrites the client-side files.

### Analysis

```bash
python3 -B analysis/week1.py --logs logs
```

The output reports standalone throughput, concurrent throughput, `(A+B)/A alone`, and the airtime shares estimated from transmitted bytes and PHY bitrate.

## L-2 Airtime Fairness Controller

Compare concurrent A+B downloads with the airtime fairness controller off and on.
Use the same A/B positions as L-1 and keep the normal AP running.

### Measuring (2 conditions × 3 reps = 6 runs)

On the **AP**, run one condition at a time:
```bash
sudo ./scripts/l2_session.sh off <rep> 85
sudo ./scripts/l2_session.sh on  <rep> 85
```

The script starts the logger and, for `on`, the controller.
After START appears, start **A and B together within 10 seconds**.

On **Client A (Windows Command Prompt)**:
```bash
iperf3 -c 192.168.50.1 -p 5201 -R -t 70 > iperf3_A.txt
```

On **Client B (Ubuntu)**:
```bash
iperf3 -c 192.168.50.1 -p 5202 -R -t 70 | tee iperf3_B.txt
```

Wait for both clients and the AP session to finish.
Copy `iperf3_A.txt`, `iperf3_B.txt` and `bsss.txt` into the session folder printed by the AP script before the next run.
For controller-on runs, keep `controller_log.csv` and `controller_stdout.txt` in that folder.
The script stops the controller and removes its queue settings automatically.

### Analysis

```bash
python3 -B analysis/week1.py --logs logs
```

The output compares aggregate throughput and B's airtime share with the controller off and on.
Throughput gain is `(on - off) / off × 100%`.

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

After the AP script prints the measurement instructions, start the external download on **Client A** (limit ~50 MB):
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
The response-time distribution is in [A-1_cdf.png](report/A-1_cdf.png).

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
Following the instructor's X-1 clarification, compare HTB with fq_codel leaves against
the same HTB with its default pfifo leaves, with the controller ON in both cases.
The script names remain `fq_codel_under` (fq_codel leaves) and `fq_codel_off` (default leaves).

### Measuring (4 conditions × 3 reps = 12 runs)

On the **AP**:
```bash
sudo ./scripts/measure_x1.sh ctrl_off fq_codel_off   <rep> 900
sudo ./scripts/measure_x1.sh ctrl_on  fq_codel_off   <rep> 900
sudo ./scripts/measure_x1.sh ctrl_off fq_codel_under <rep> 900
sudo ./scripts/measure_x1.sh ctrl_on  fq_codel_under <rep> 900
```

The interaction (joint effect vs. sum of single effects) uses these four conditions.
With the controller OFF, `fq_codel_under` installs fq_codel at the root.
After START, run on **A and B simultaneously** (Ubuntu Bash / Windows Git Bash):
```bash
bash scripts/measure_x1_client.sh A 70 # Client A
bash scripts/measure_x1_client.sh B 70 # Client B; also saves ping_B.txt
```

The client script runs iperf, ping (B), and HTTP together. Logs are saved in the client's home folder.
After BOTH clients finish and both HTTP logs end with `# COMPLETE`, press Enter on the AP.
Copy `iperf3_A.txt`, `iperf3_B.txt`, `ping_B.txt`, `http_times_A.txt` and `http_times_B.txt` into the AP folder.
Both HTTP downloads must finish before 900 seconds; increase it if needed.
Old `fq_codel_above` IFB runs are retained as additional data and excluded from the four-condition comparison.
Do not combine these runs with earlier sessions that measured HTTP after iperf.

### Analysis

```bash
python3 -B analysis/week2.py --x1 logs/<session_folder>
python3 -B analysis/week2.py --x1 logs --plot # Four conditions; prints fq_codel leaves - pfifo leaves RTT
```

The summary includes mean/variance, joint/baseline throughput ratios and interaction effects.
`x1_placement.csv` reports fq_codel leaves minus pfifo leaves, paired by repetition.
The four-condition graph is in [X-1.png](report/X-1.png).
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
The full time series is in [X-2.png](report/X-2.png).
Client launch times assume aligned clocks; startup uncertainty and missing IP counters are noted in the output.
