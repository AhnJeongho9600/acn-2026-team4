#!/usr/bin/env python3
"""Run timestamped X-1/X-2 client measurements on Windows or Linux.

Examples (run A and B together; use python instead of python3 on Windows):
  python3 scripts/crosslayer_client.py throughput A --duration 70
  python3 scripts/crosslayer_client.py http A
  python3 scripts/crosslayer_client.py throughput B --duration 1830

iperf3/curl remain the measurement tools. Raw text is retained and uploaded to
the AP session together with clock calibration and interval timestamps. No client
clock synchronization or privileged client commands are required. Interval epoch
alignment is estimated from force-flushed interval arrival times (not wire-level
packet timestamps); calibration round-trip uncertainty is retained in the log.
"""
import argparse
import json
import locale
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import urllib.request

INTERVAL = re.compile(r'\[\s*\d+\]\s+(\d+\.\d+)-(\d+\.\d+)\s+sec\s+\S+\s+\S+\s+([\d.]+)\s+([KMG]?bits/sec)')
RTT = re.compile(r'([=<])\s*([\d.]+)\s*ms\b', re.I)


def request(base, path, body=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def sync(base):
    candidates = []
    for _ in range(3):
        t0 = time.monotonic()
        data = request(base, '/time')
        t1 = time.monotonic()
        if not data.get('active'):
            raise RuntimeError('AP session is no longer active')
        candidates.append({'mono': (t0 + t1) / 2, 'epoch': data['epoch'],
                           'rtt_s': t1 - t0, 'session_id': data['session_id']})
    return min(candidates, key=lambda c: c['rtt_s'])


def epoch_mapper(first, last):
    dt = last['mono'] - first['mono']
    slope = (last['epoch'] - first['epoch']) / dt if dt > 0 else 1.0
    if not 0.995 <= slope <= 1.005:
        raise ValueError('AP clock discontinuity; timestamps cannot be aligned reliably')
    return lambda mono: first['epoch'] + (mono - first['mono']) * slope


def intervals_from_raw(raw, to_epoch):
    parsed = []
    for row in raw:
        if re.search(r'\b(sender|receiver)\b', row['text']):
            continue
        m = INTERVAL.search(row['text'])
        if not m:
            continue
        a, b, rate, unit = m.groups()
        a, b = float(a), float(b)
        if b <= a:
            continue
        rate = float(rate) * {'bits/sec': 1e-6, 'Kbits/sec': 1e-3, 'Mbits/sec': 1, 'Gbits/sec': 1e3}[unit]
        parsed.append((a, b, rate, to_epoch(row['mono'])))
    if not parsed:
        raise ValueError('no iperf3 interval lines; check --forceflush support and raw output')
    # Printing cannot precede the interval end. The smallest observed delay is
    # less biased by occasional console/CPU stalls than using each arrival as a bin.
    origin = min(observed - end for start, end, rate, observed in parsed)
    return [{'start': origin + a, 'end': origin + b, 'mbps': rate} for a, b, rate, _ in parsed]


def run(args):
    base = f'http://{args.server}:{args.api_port}'
    first = sync(base)
    folder = Path(args.out) if args.out else Path('client_logs') / (first['session_id'][:8] + '_' + args.role + '_' + args.phase)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'client_{args.role}_{args.phase}.json'
    if target.exists():
        raise ValueError('client output already exists; use a new --out directory')
    data = {'schema': 1, 'session_id': first['session_id'], 'role': args.role,
            'phase': args.phase, 'clock_start': first, 'success': False, 'raw_files': {}}
    raw, ping_raw, samples = [], [], []
    ping = None
    ping_thread = None
    try:
        if args.phase == 'throughput':
            if args.duration < 60:
                raise ValueError('throughput measurement must last at least 60 seconds')
            if args.role == 'A':
                ping_cmd = ['ping', '-n', str(args.duration + 2), args.server] if os.name == 'nt' else ['ping', '-n', '-i', '1', '-c', str(args.duration + 2), args.server]
                ping = subprocess.Popen(ping_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding=locale.getpreferredencoding(False), errors='replace')
                def read_ping():
                    for line in ping.stdout:
                        ping_raw.append({'mono': time.monotonic(), 'text': line.rstrip()})
                ping_thread = threading.Thread(target=read_ping, daemon=True)
                ping_thread.start()
            port = 5201 if args.role == 'A' else 5202
            cmd = [args.iperf, '-c', args.server, '-p', str(port), '-R', '-t', str(args.duration), '-i', '1', '--forceflush']
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding=locale.getpreferredencoding(False), errors='replace')
            ready = False
            try:
                for line in proc.stdout:
                    row = {'mono': time.monotonic(), 'text': line.rstrip()}
                    raw.append(row); print(row['text'], flush=True)
                    if not ready and INTERVAL.search(row['text']):
                        request(base, '/ready', {**{k: data[k] for k in ('session_id', 'role', 'phase')}})
                        ready = True
                data['returncode'] = proc.wait()
            finally:
                if proc.poll() is None:
                    proc.terminate(); proc.wait(timeout=10)
            if data['returncode'] != 0:
                raise RuntimeError('iperf3 failed; see retained raw output')
        else:
            data['expected_bytes'] = args.bytes
            data['count'] = args.count
            for i in range(1, args.count + 1):
                url = f'http://{args.server}:8080/segments/seg_{i:03d}.bin'
                t0 = time.monotonic()
                r = subprocess.run([args.curl, '-f', '-sS', '-o', os.devnull, '-w', '%{http_code} %{size_download} %{time_total}', url],
                                   capture_output=True, text=True)
                t1 = time.monotonic()
                row = {'segment': i, 'start_mono': t0, 'end_mono': t1, 'returncode': r.returncode,
                       'curl_stdout': r.stdout, 'curl_stderr': r.stderr}
                samples.append(row)
                values = r.stdout.split()
                if r.returncode or len(values) != 3:
                    raise RuntimeError(f'HTTP segment {i} failed')
                row.update(http_code=int(values[0]), bytes=int(values[1]), completion_ms=float(values[2]) * 1000)
                if row['http_code'] != 200 or row['bytes'] != args.bytes:
                    raise RuntimeError(f'HTTP segment {i} was not a complete expected-size file')
                print(f'{i:3d} {row["completion_ms"]:.3f}', flush=True)
        last = sync(base)
        if last['session_id'] != first['session_id']:
            raise RuntimeError('AP session changed during measurement')
        data['clock_end'] = last
        mapper = epoch_mapper(first, last)
        if args.phase == 'throughput':
            data['intervals'] = intervals_from_raw(raw, mapper)
            data['ping'] = []
            for p in ping_raw:
                m = RTT.search(p['text']) if 'ttl' in p['text'].lower() else None
                if m:
                    value = float(m.group(2))
                    if m.group(1) == '<' and value == 1:
                        value = 0.5
                    data['ping'].append({'epoch': mapper(p['mono']), 'rtt_ms': value})
        else:
            for row in samples:
                row['start_epoch'], row['end_epoch'] = mapper(row['start_mono']), mapper(row['end_mono'])
        data['success'] = True
    except Exception as exc:
        data['error'] = str(exc)
        print('ERROR:', exc, flush=True)
    finally:
        if ping is not None:
            if ping.poll() is None:
                ping.terminate()
            ping.wait(timeout=10)
            if ping_thread:
                ping_thread.join(timeout=5)
        data['raw_intervals'] = raw
        data['raw_ping'] = ping_raw
        data['http_samples'] = samples
        if args.phase == 'throughput':
            data['raw_files'][f'iperf3_{args.role}.txt'] = '\n'.join(x['text'] for x in raw) + '\n'
            if args.role == 'A':
                data['raw_files']['ping_A.txt'] = '\n'.join(x['text'] for x in ping_raw) + '\n'
        else:
            text = f'# expected_bytes={args.bytes} count={args.count}\n'
            for row in samples:
                text += '# ' + json.dumps(row) + '\n'
                if row.get('http_code') == 200 and row.get('bytes') == args.bytes and row.get('returncode') == 0:
                    text += f'{row["segment"]} {row["completion_ms"]:.3f}\n'
            text += '# COMPLETE\n' if data['success'] else '# INCOMPLETE\n'
            data['raw_files'][f'http_{args.role}.txt'] = text
        target.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        for name, text in data['raw_files'].items():
            (folder / name).write_text(text, encoding='utf-8')
    try:
        request(base, '/result', data)
        print(f'Raw result uploaded to the AP; local copy: {target}', flush=True)
    except Exception as exc:
        print(f'Upload failed: {exc}. Retain {target}; this session must be checked.', flush=True)
        return 1
    return 0 if data['success'] else 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase', choices=['throughput', 'http']); p.add_argument('role', choices=['A', 'B'])
    p.add_argument('--server', default='192.168.50.1'); p.add_argument('--api-port', type=int, default=8765)
    p.add_argument('--duration', type=int, default=70); p.add_argument('--count', type=int, default=100)
    p.add_argument('--bytes', type=int, default=2097152); p.add_argument('--out')
    p.add_argument('--iperf', default='iperf3'); p.add_argument('--curl', default='curl')
    args = p.parse_args()
    if args.count != 100 or args.bytes <= 0:
        p.error('HTTP experiments require 100 segments and a positive byte count')
    return run(args)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc))
