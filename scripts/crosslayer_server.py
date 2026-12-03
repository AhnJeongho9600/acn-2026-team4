#!/usr/bin/env python3
"""AP-clock timestamps and additional raw evidence for X-1/X-2.

The existing logger and controller are unchanged. This small local HTTP service
lets Windows/Linux clients align their interval logs to the AP clock and upload
their raw results. It also records IFB/WLAN queues, IP counters, and TCP state.
For X-2, the 60/1800-second window starts only after BOTH clients report their
first throughput interval. Movement reminders use that window, not script start.
Record an actual arrival with: python3 scripts/crosslayer_server.py mark P2
"""
import argparse
import http.server
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import urllib.request
import uuid


def save(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temp.replace(path)


def command(args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=5)
    if p.returncode:
        raise RuntimeError(' '.join(args) + ': ' + p.stderr.strip())
    return p.stdout


def configuration(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k, v = line.split('=', 1)
                result[k.strip()] = v.strip().strip('\"\'')
    return result


def probe(args):
    wlan = json.loads(command(['tc', '-s', '-j', 'qdisc', 'show', 'dev', args.wlan]))
    root = next((q for q in wlan if q.get('root')), {})
    if args.controller_pid:
        os.kill(args.controller_pid, 0)
    os.kill(args.logger_pid, 0)
    result = {'epoch': time.time(), 'wlan_qdisc': wlan}
    if args.kind == 'x1':
        leaf = 'fq_codel' if args.qdisc == 'fq_codel' and args.placement == 'above' else 'pfifo_fast'
        upstream = 'fq_codel' if args.qdisc == 'fq_codel' and args.placement == 'below' else 'pfifo_fast'
        expected_root = 'htb' if args.controller_pid else leaf
        if root.get('kind') != expected_root:
            raise RuntimeError('WLAN root differs from requested X-1 configuration')
        if args.controller_pid:
            for parent in ('1:10', '1:20', '1:30'):
                if not any(q.get('parent') == parent and q.get('kind') == leaf for q in wlan):
                    raise RuntimeError('Wrong or missing leaf qdisc on ' + parent)
        result['ifb_qdisc'] = json.loads(command(['tc', '-s', '-j', 'qdisc', 'show', 'dev', args.ifb]))
        if not any(q.get('root') and q.get('kind') == upstream for q in result['ifb_qdisc']):
            raise RuntimeError('IFB qdisc differs from requested X-1 placement')
        result['redirect_raw'] = command(['tc', '-s', 'filter', 'show', 'dev', args.wlan, 'egress'])
        if args.ifb not in result['redirect_raw'] or 'redirect' not in result['redirect_raw'].lower():
            raise RuntimeError('Missing WLAN-to-IFB redirect')
    elif root.get('kind') != 'htb':
        raise RuntimeError('X-2 requires the L-2 HTB controller to remain active')
    result['ip_snmp_raw'] = Path('/proc/net/snmp').read_text()
    result['tcp_raw'] = command(['ss', '-tin', 'state', 'established'])
    return result


def run(args):
    folder = Path(args.folder)
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / 'session.json').exists():
        raise RuntimeError('Session already has metadata; use a new repetition/folder')
    conf = configuration(Path(__file__).resolve().parents[1] / 'config/general.conf')
    positions = []
    if args.kind != 'x1':
        if args.kind == 'baseline':
            positions = [args.position]
        else:
            positions = [s.strip() for s in Path(args.positions).read_text(encoding='utf-8').splitlines()
                         if s.strip() and not s.lstrip().startswith('#')]
            if len(positions) != 6 or len(set(positions)) != 6:
                raise ValueError('positions file must contain six distinct position IDs, one per line')
        if any(not p or any(c.isspace() for c in p) for p in positions):
            raise ValueError('Use nonempty position IDs without spaces')
    first_probe = probe(args)  # Validate actual queues BEFORE accepting clients.
    now = time.time()
    meta = {'schema': 1, 'session_id': str(uuid.uuid4()), 'kind': args.kind,
            'started_epoch': now, 'duration_s': args.duration, 'ctrl': args.ctrl,
            'qdisc': args.qdisc, 'placement': args.placement, 'rep': args.rep,
            'position': args.position, 'positions': positions, 'wlan_if': args.wlan,
            'ifb_if': args.ifb if args.kind == 'x1' else None,
            'topology_version': 'ifb-egress-v1' if args.kind == 'x1' else 'original-l2',
            'utc_offset_s': int(time.localtime().tm_gmtoff), 'config': conf,
            'controller_pid': args.controller_pid, 'logger_pid': args.logger_pid,
            'success': False, 'reason': 'running'}
    save(folder / 'session.json', meta)
    save(folder / 'queues_initial.json', first_probe)
    lock = threading.RLock()
    state = {'active': True, 'ready': {}, 'results': set(), 'window': None,
             'next_position': 1, 'stop': False, 'reason': None}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, data):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != '/time':
                self.reply(404, {'error': 'not found'}); return
            with lock:
                self.reply(200, {'epoch': time.time(), 'session_id': meta['session_id'],
                                'active': state['active'], 'kind': args.kind})

        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 16 * 1024 * 1024:
                    raise ValueError('invalid request size')
                body = json.loads(self.rfile.read(length))
                with lock:
                    if not state['active']:
                        raise ValueError('measurement session is no longer active')
                    if self.path == '/mark':
                        if args.kind != 'x2' or state['window'] is None:
                            raise ValueError('no X-2 window is active')
                        i = state['next_position']
                        if i >= len(positions) or body.get('position') != positions[i]:
                            raise ValueError('expected next position: ' + (positions[i] if i < len(positions) else 'none'))
                        ts = time.time()
                        if ts >= state['window']['end_epoch']:
                            raise ValueError('the 30-minute window has ended')
                        with (folder / 'moves.txt').open('a', encoding='utf-8') as f:
                            f.write(f'{ts:.6f} {positions[i]}\n')
                        state['next_position'] += 1
                        self.reply(200, {'epoch': ts, 'position': positions[i]}); return
                    role, phase = body.get('role'), body.get('phase')
                    if role not in ('A', 'B') or phase not in ('throughput', 'http'):
                        raise ValueError('invalid client/phase')
                    if body.get('session_id') != meta['session_id']:
                        raise ValueError('client belongs to a different AP session')
                    if self.path == '/ready':
                        if phase == 'throughput':
                            state['ready'].setdefault(role, time.time())
                            if args.kind != 'x1' and len(state['ready']) == 2 and state['window'] is None:
                                start = time.time()
                                seconds = 60 if args.kind == 'baseline' else 1800
                                state['window'] = {'start_epoch': start, 'end_epoch': start + seconds,
                                                   'duration_s': seconds}
                                save(folder / 'window.json', state['window'])
                                (folder / 'moves.txt').write_text(f'{start:.6f} {positions[0]}\n', encoding='utf-8')
                                print(f'Measurement window started: {start:.6f}, position {positions[0]}', flush=True)
                        self.reply(200, {'ok': True}); return
                    if self.path == '/result':
                        key = (role, phase)
                        if key in state['results']:
                            raise ValueError('result already exists; do not mix repeated runs')
                        body['received_epoch'] = time.time()
                        save(folder / f'client_{role}_{phase}.json', body)
                        allowed = {f'iperf3_{role}.txt', 'ping_A.txt'} if phase == 'throughput' else {f'http_{role}.txt'}
                        for name, text in body.get('raw_files', {}).items():
                            if name in allowed and isinstance(text, str):
                                (folder / name).write_text(text, encoding='utf-8')
                        state['results'].add(key)
                        if not body.get('success'):
                            state['reason'] = f'{role} {phase} failed; see client raw result'
                        self.reply(200, {'saved': True}); return
                    raise ValueError('unknown endpoint')
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                self.reply(400, {'error': str(exc)})

    server = http.server.ThreadingHTTPServer((args.bind, args.port), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def stop(*_):
        state['stop'] = True
        state['reason'] = 'session interrupted'
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    start_mono = time.monotonic()
    next_tick = start_mono
    reminders = set()
    print(f'AP clock/result service ready on {args.bind}:{args.port}; session {meta["session_id"]}', flush=True)
    (folder / 'capture_ready').write_text(meta['session_id'], encoding='utf-8')
    try:
        with (folder / 'crosslayer.jsonl').open('w', encoding='utf-8') as log:
            while not state['stop'] and time.monotonic() - start_mono < args.duration:
                point = probe(args)
                log.write(json.dumps(point) + '\n'); log.flush()
                with lock:
                    window = state['window']
                    if args.kind != 'x1' and window is None and time.monotonic() - start_mono > args.start_timeout:
                        raise RuntimeError('both clients did not start in time; retain this failed run and repeat')
                    if window and args.kind == 'x2':
                        for i in range(1, 6):
                            if i not in reminders and time.time() >= window['start_epoch'] + 300 * i:
                                print(f'MOVE B to {positions[i]}; after arrival run: python3 scripts/crosslayer_server.py mark {positions[i]} --port {args.port}', flush=True)
                                reminders.add(i)
                next_tick += 1.0
                time.sleep(max(0, next_tick - time.monotonic()))
        required = {(r, p) for r in ('A', 'B') for p in (('throughput', 'http') if args.kind == 'x1' else ('throughput',))}
        if state['reason']:
            raise RuntimeError(state['reason'])
        if not required <= state['results']:
            raise RuntimeError('missing completed client results: ' + str(sorted(required - state['results'])))
        if args.kind != 'x1':
            if state['window'] is None or time.time() < state['window']['end_epoch']:
                raise RuntimeError('measurement window did not finish')
            if args.kind == 'x2' and state['next_position'] != 6:
                raise RuntimeError('missing actual movement records')
        save(folder / 'queues_final.json', probe(args))
        meta.update(success=True, reason='complete')
    except Exception as exc:
        meta['reason'] = str(exc)
        print('ERROR:', exc, flush=True)
    finally:
        with lock:
            state['active'] = False
        meta['ended_epoch'] = time.time()
        save(folder / 'session.json', meta)
        server.shutdown(); server.server_close()
    return 0 if meta['success'] else 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    mark = sub.add_parser('mark')
    mark.add_argument('position'); mark.add_argument('--port', type=int, default=8765)
    mark.add_argument('--server', default='192.168.50.1')
    serve = sub.add_parser('serve')
    serve.add_argument('folder'); serve.add_argument('--kind', choices=['x1', 'x2', 'baseline'], required=True)
    serve.add_argument('--duration', type=int, required=True)
    serve.add_argument('--wlan', required=True); serve.add_argument('--ifb', default='ifb_x1')
    serve.add_argument('--controller-pid', type=int, default=0); serve.add_argument('--logger-pid', type=int, required=True)
    serve.add_argument('--ctrl', default='ctrl_on'); serve.add_argument('--qdisc', default='pfifo_fast')
    serve.add_argument('--placement', default='above'); serve.add_argument('--rep', type=int, default=1)
    serve.add_argument('--positions'); serve.add_argument('--position', default='')
    serve.add_argument('--start-timeout', type=int, default=20)
    serve.add_argument('--bind', default='192.168.50.1'); serve.add_argument('--port', type=int, default=8765)
    args = p.parse_args()
    if args.command == 'mark':
        req = urllib.request.Request(f'http://{args.server}:{args.port}/mark',
              data=json.dumps({'position': args.position}).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=5) as r:
            print(r.read().decode())
        return 0
    return run(args)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc))
