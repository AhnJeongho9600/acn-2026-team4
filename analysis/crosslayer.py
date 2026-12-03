#!/usr/bin/env python3
"""Recompute X-1/X-2 from raw client observations and AP-clock evidence.

No missing samples are filled with zeros. Invalid/incomplete runs fail explicitly.
HTTP p95 uses linear interpolation, index (n-1)*0.95. Repetition variance uses n-1.
One-second throughput is the time-weighted sum of the two received iperf3 rates.
Layer indicators are evidence for investigation, not proof of a causal mechanism.
"""
import bisect
import csv
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import re
import statistics as st
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from crosslayer_client import epoch_mapper, intervals_from_raw, RTT

METRICS = ['aggregate_mbps', 'loaded_rtt_ms', 'http_A_p95_ms', 'http_B_p95_ms']


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def write_csv(path, rows):
    if not rows:
        return
    with Path(path).open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


def percentile(values, fraction=.95):
    values = sorted(values)
    if not values:
        raise ValueError('empty percentile input')
    x = (len(values) - 1) * fraction
    a = int(x); b = min(a + 1, len(values) - 1)
    return values[a] + (x - a) * (values[b] - values[a])


def mean_variance(values):
    return {'mean': st.mean(values), 'variance': st.variance(values) if len(values) > 1 else None,
            'n': len(values)}


def session(folder, kind=None):
    folder = Path(folder)
    meta = read_json(folder / 'session.json')
    if not meta.get('success'):
        raise ValueError(f'{folder.name}: invalid session: {meta.get("reason")}')
    if kind and meta.get('kind') != kind:
        raise ValueError(f'{folder}: expected {kind}, got {meta.get("kind")}')
    return meta


def client(folder, role, phase, meta):
    path = Path(folder) / f'client_{role}_{phase}.json'
    data = read_json(path)
    if not data.get('success') or data.get('session_id') != meta['session_id']:
        raise ValueError(f'{path}: failed result or mismatched AP session')
    if data['clock_start']['session_id'] != meta['session_id'] or data['clock_end']['session_id'] != meta['session_id']:
        raise ValueError(f'{path}: clock calibration belongs to another session')
    if not meta['started_epoch'] <= data['clock_start']['epoch'] < data['clock_end']['epoch'] <= meta['ended_epoch']:
        raise ValueError(f'{path}: measurement/calibration extends outside active AP configuration')
    return data, epoch_mapper(data['clock_start'], data['clock_end'])


def flow(folder, role, meta):
    data, mapper = client(folder, role, 'throughput', meta)
    # Recompute from raw text and timestamps; do not trust cached client metrics.
    rows = intervals_from_raw(data['raw_intervals'], mapper)
    for previous, current in zip(rows, rows[1:]):
        if abs(current['start'] - previous['end']) > .0001:
            raise ValueError(f'{folder}: {role} throughput has a gap/overlap; no zero filling is allowed')
    return rows, data, mapper


def average_rate(rows, start, end):
    coverage = weighted = 0.0
    for row in rows:
        overlap = max(0.0, min(end, row['end']) - max(start, row['start']))
        coverage += overlap; weighted += overlap * row['mbps']
    if abs(coverage - (end - start)) > .001:
        raise ValueError(f'missing throughput coverage in {start:.3f}..{end:.3f}: {coverage:.3f}s')
    return weighted / (end - start)


def combined_bins(a, b, start, seconds):
    return [{'epoch': start + i, 'elapsed_s': i,
             'A_mbps': average_rate(a, start + i, start + i + 1),
             'B_mbps': average_rate(b, start + i, start + i + 1)} for i in range(seconds)]


def http_result(folder, role, meta):
    data, mapper = client(folder, role, 'http', meta)
    samples = data['http_samples']
    if data.get('count') != 100 or len(samples) != 100:
        raise ValueError(f'{folder}: {role} HTTP requires 100 complete segments')
    if [s['segment'] for s in samples] != list(range(1, 101)):
        raise ValueError('HTTP segment IDs are missing, duplicated, or out of order')
    values = []
    for row in samples:
        raw = row['curl_stdout'].split()
        if row['returncode'] != 0 or len(raw) != 3 or int(raw[0]) != 200 or int(raw[1]) != data['expected_bytes']:
            raise ValueError(f'{folder}: {role} failed/incomplete HTTP segment {row["segment"]}')
        value = float(raw[2]) * 1000
        if value < 0:
            raise ValueError('negative HTTP duration')
        values.append(value)
    start, end = mapper(samples[0]['start_mono']), mapper(samples[-1]['end_mono'])
    if start < meta['started_epoch'] or end > meta['ended_epoch']:
        raise ValueError('HTTP measurement outlasted the AP condition')
    return percentile(values), start, end


def x1_session(folder):
    folder = Path(folder); meta = session(folder, 'x1')
    if meta.get('topology_version') != 'ifb-egress-v1':
        raise ValueError('Do not mix legacy no-IFB runs with the new placement comparison')
    final = read_json(folder / 'queues_final.json')
    if max((q.get('bytes', 0) for q in final.get('ifb_qdisc', [])), default=0) < 1024 * 1024:
        raise ValueError('IFB counters do not demonstrate measurement traffic through the upstream stage')
    a, adata, amap = flow(folder, 'A', meta)
    b, _, _ = flow(folder, 'B', meta)
    start, end = max(a[0]['start'], b[0]['start']), min(a[-1]['end'], b[-1]['end'])
    if end - start < 60:
        raise ValueError('X-1 requires at least 60 seconds of concurrent A/B throughput')
    pings = []
    for p in adata['raw_ping']:
        if not start <= amap(p['mono']) <= end or 'ttl' not in p['text'].lower():
            continue
        m = RTT.search(p['text'])
        if m:
            value = float(m.group(2)); pings.append(.5 if m.group(1) == '<' and value == 1 else value)
    if not pings:
        raise ValueError('no AP RTT samples during the common throughput window')
    ha, sa, ea = http_result(folder, 'A', meta)
    hb, sb, eb = http_result(folder, 'B', meta)
    if abs(sa - sb) > 2:
        raise ValueError('HTTP clients started more than 2 seconds apart; repeat with a coordinated start')
    return {'folder': str(folder), 'placement': meta['placement'], 'ctrl': meta['ctrl'],
            'qdisc': meta['qdisc'], 'rep': meta['rep'], 'concurrent_s': end - start,
            'aggregate_mbps': average_rate(a, start, end) + average_rate(b, start, end),
            'loaded_rtt_ms': st.mean(pings), 'ping_samples': len(pings),
            'http_A_p95_ms': ha, 'http_B_p95_ms': hb, 'http_start_skew_s': abs(sa - sb)}


def analyze_x1(path, output, plot=False):
    path, output = Path(path), Path(output); output.mkdir(parents=True, exist_ok=True)
    if (path / 'session.json').exists():
        result = x1_session(path)
        write_json(output / 'x1_session.json', result)
        print(json.dumps(result, indent=2)); return result
    latest = {}
    for f in sorted(path.glob('*/session.json')):
        meta = read_json(f)
        if meta.get('kind') == 'x1':
            # Keep repetitions distinct; a failed latest run is reported, never hidden.
            key = (meta['placement'], meta['ctrl'], meta['qdisc'], meta['rep'])
            if key not in latest or meta['started_epoch'] > latest[key][0]:
                latest[key] = (meta['started_epoch'], f.parent)
    rows = [x1_session(f) for _, f in latest.values()]
    groups, summary, interactions = {}, [], []
    for placement in ('above', 'below'):
        for ctrl in ('ctrl_off', 'ctrl_on'):
            for qdisc in ('pfifo_fast', 'fq_codel'):
                selected = [r for r in rows if (r['placement'], r['ctrl'], r['qdisc']) == (placement, ctrl, qdisc)]
                if len(selected) < 3:
                    raise ValueError(f'{placement}/{ctrl}/{qdisc}: need at least 3 valid repetitions, found {len(selected)}')
                groups[(placement, ctrl, qdisc)] = {m: mean_variance([r[m] for r in selected]) for m in METRICS}
                for metric, stats in groups[(placement, ctrl, qdisc)].items():
                    summary.append({'placement': placement, 'ctrl': ctrl, 'qdisc': qdisc, 'metric': metric, **stats})
        for metric in METRICS:
            y00 = groups[(placement, 'ctrl_off', 'pfifo_fast')][metric]['mean']
            y10 = groups[(placement, 'ctrl_on', 'pfifo_fast')][metric]['mean']
            y01 = groups[(placement, 'ctrl_off', 'fq_codel')][metric]['mean']
            y11 = groups[(placement, 'ctrl_on', 'fq_codel')][metric]['mean']
            interactions.append({'placement': placement, 'metric': metric, 'baseline': y00,
                                 'controller_effect': y10-y00, 'fq_effect': y01-y00,
                                 'joint_effect': y11-y00, 'interaction': y11-y10-y01+y00})
    write_csv(output / 'x1_runs.csv', rows); write_csv(output / 'x1_summary.csv', summary)
    write_csv(output / 'x1_interactions.csv', interactions)
    write_json(output / 'x1_results.json', {'summary': summary, 'interactions': interactions,
                                         'formula': 'interaction = y11 - y10 - y01 + y00'})
    if plot:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(2, 4, figsize=(16, 7))
        for ri, placement in enumerate(('above', 'below')):
            for ci, metric in enumerate(METRICS):
                cells = [groups[(placement, c, q)][metric] for c, q in
                         [('ctrl_off','pfifo_fast'),('ctrl_on','pfifo_fast'),('ctrl_off','fq_codel'),('ctrl_on','fq_codel')]]
                axes[ri, ci].bar(range(4), [v['mean'] for v in cells], yerr=[v['variance']**.5 for v in cells], capsize=3)
                axes[ri, ci].set_xticks(range(4), ['off/off','on/off','off/on','on/on'])
                axes[ri, ci].set_title(placement + ': ' + metric)
        fig.tight_layout(); fig.savefig(output / 'x1.png', dpi=160); plt.close(fig)
    print(f'X-1: {len(rows)} valid runs; output: {output}')
    return {'summary': summary, 'interactions': interactions}


def window_rates(folder, kind):
    meta = session(folder, kind); window = read_json(Path(folder) / 'window.json')
    seconds = 60 if kind == 'baseline' else 1800
    if window['duration_s'] != seconds or abs(window['end_epoch'] - window['start_epoch'] - seconds) > .001:
        raise ValueError('wrong measurement window length')
    a, _, _ = flow(folder, 'A', meta); b, _, _ = flow(folder, 'B', meta)
    rows = combined_bins(a, b, window['start_epoch'], seconds)
    for row in rows:
        row['aggregate_mbps'] = row['A_mbps'] + row['B_mbps']
    return meta, window, rows


def station_points(folder, meta):
    """Use actual logger timestamps, with the AP's recorded UTC offset."""
    path = Path(folder) / 'station_dump.txt'
    points, current, mac = [], None, None
    for line_no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if line.startswith('=== TIMESTAMP '):
            stamp = line[len('=== TIMESTAMP '):].split(' ===')[0]
            dt = datetime.fromisoformat(stamp)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone(timedelta(seconds=meta['utc_offset_s'])))
            current = {'epoch': dt.timestamp(), 'stations': {}, 'source': f'{path}:{line_no}'}
            points.append(current); mac = None
        elif line.startswith('Station ') and current is not None:
            mac = line.split()[1].lower(); current['stations'][mac] = {}
        elif current is not None and mac and ':' in line:
            key, value = line.strip().split(':', 1)
            m = re.search(r'-?\d+(?:\.\d+)?', value)
            if m and key in ('signal', 'tx bitrate', 'tx retries', 'tx failed'):
                current['stations'][mac][key] = float(m.group())
    return points


def cross_points(folder):
    path = Path(folder) / 'crosslayer.jsonl'
    result = []
    for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        row = json.loads(line); row['source'] = f'{path}:{n}'; result.append(row)
    return result


def snmp(raw):
    lines = raw.splitlines(); result = {}
    for a, b in zip(lines[::2], lines[1::2]):
        keys, values = a.split(), b.split()
        if keys and values and keys[0] == values[0]:
            result.update({keys[0].rstrip(':') + '.' + k: int(v) for k, v in zip(keys[1:], values[1:])})
    return result


def layer_evidence(start, end, stations, cross, baseline_rates):
    observed = [p for p in stations if start - 1 <= p['epoch'] <= end + 1]
    stats = [p for p in cross if start - 1 <= p['epoch'] <= end + 1]
    candidates, evidence = [], []
    for p in observed:
        for mac, fields in p['stations'].items():
            ref = baseline_rates.get(mac)
            if ref and fields.get('tx bitrate', ref) < .8 * ref:
                candidates.append('physical')
                evidence.append(f'{p["source"]} {mac} bitrate={fields.get("tx bitrate")} baseline={ref:.3f} Mbit/s')
    for a, b in zip(observed, observed[1:]):
        for mac, fields in b['stations'].items():
            old = a['stations'].get(mac, {})
            for key in ('tx retries', 'tx failed'):
                if fields.get(key, 0) > old.get(key, fields.get(key, 0)):
                    candidates.append('link'); evidence.append(f'{a["source"]} -> {b["source"]} {mac} {key} increased')
    for a, b in zip(stats, stats[1:]):
        na, nb = snmp(a.get('ip_snmp_raw', '')), snmp(b.get('ip_snmp_raw', ''))
        for key in ('Ip.InDiscards', 'Ip.OutDiscards', 'Ip.OutNoRoutes', 'Tcp.RetransSegs'):
            if nb.get(key, 0) > na.get(key, nb.get(key, 0)):
                candidates.append('transport' if key.startswith('Tcp.') else 'network')
                evidence.append(f'{a["source"]} -> {b["source"]} {key} +{nb[key]-na[key]} (AP-wide counter)')
        oldq = {(q.get('kind'), q.get('parent'), q.get('handle')): q for q in a.get('wlan_qdisc', [])}
        for q in b.get('wlan_qdisc', []):
            old = oldq.get((q.get('kind'), q.get('parent'), q.get('handle')), {})
            if q.get('drops', 0) > old.get('drops', q.get('drops', 0)):
                candidates.append('transport'); evidence.append(f'{b["source"]} qdisc {q.get("handle")} drops increased')
    refs = [p['source'] for p in (observed[:1] + stats[:1])]
    return ';'.join(sorted(set(candidates))) or 'undetermined', ' | '.join(dict.fromkeys(evidence)) or 'Inspect ' + '; '.join(refs)


def analyze_x2(path, baselines, output, plot=False):
    path, output = Path(path), Path(output); output.mkdir(parents=True, exist_ok=True)
    meta, window, rows = window_rates(path, 'x2')
    manifest = Path(baselines)
    baseline_groups, baseline_phy, used = {}, {}, set()
    with manifest.open(newline='', encoding='utf-8-sig') as f:
        for record in csv.DictReader(f):
            position, folder = record['position'], Path(record['folder'])
            if not folder.is_absolute():
                folder = manifest.parent / folder
            folder = folder.resolve()
            if folder in used:
                raise ValueError('baseline folder is listed more than once')
            used.add(folder)
            bm, bw, br = window_rates(folder, 'baseline')
            if bm['position'] != position:
                raise ValueError('baseline manifest position differs from session metadata')
            for key in ('CLIENT_A_MAC','CLIENT_B_MAC','CLIENT_A_IP','CLIENT_B_IP','WLAN_IF'):
                if bm['config'].get(key) != meta['config'].get(key):
                    raise ValueError('baseline uses different clients/interface: ' + key)
            baseline_groups.setdefault(position, []).append(st.mean(r['aggregate_mbps'] for r in br))
            phy = baseline_phy.setdefault(position, {})
            for p in station_points(folder, bm):
                if bw['start_epoch'] <= p['epoch'] <= bw['end_epoch']:
                    for mac, fields in p['stations'].items():
                        if 'tx bitrate' in fields:
                            phy.setdefault(mac, []).append(fields['tx bitrate'])
    positions = meta['positions']
    for p in positions:
        if len(baseline_groups.get(p, [])) < 3:
            raise ValueError(f'{p}: need 3 independent 60-second baseline repetitions')
    baseline_stats = {p: mean_variance(baseline_groups[p]) for p in positions}
    if any(s['mean'] <= 0 for s in baseline_stats.values()):
        raise ValueError('nonpositive baseline throughput')
    moves = []
    for n, line in enumerate((path / 'moves.txt').read_text(encoding='utf-8').splitlines(), 1):
        if line.strip() and not line.startswith('#'):
            timestamp, position = line.split(); moves.append((float(timestamp), position, n))
    if [p for _, p, _ in moves] != positions or abs(moves[0][0] - window['start_epoch']) > .01:
        raise ValueError('need initial position and all five actual moves in order')
    if any(b[0] <= a[0] for a, b in zip(moves, moves[1:])) or moves[-1][0] >= window['end_epoch']:
        raise ValueError('invalid move timestamps')
    stations, cross = station_points(path, meta), cross_points(path)
    if not stations or not cross or stations[0]['epoch'] > window['start_epoch'] or stations[-1]['epoch'] < window['end_epoch'] - 2:
        raise ValueError('raw logger evidence does not cover the measurement window')
    if cross[0]['epoch'] > window['start_epoch'] or cross[-1]['epoch'] < window['end_epoch'] - 2:
        raise ValueError('cross-layer evidence does not cover the measurement window')
    for series in (stations, cross):
        if any(b['epoch'] - a['epoch'] > 3 for a, b in zip(series, series[1:])
               if a['epoch'] < window['end_epoch'] and b['epoch'] > window['start_epoch']):
            raise ValueError('raw evidence has a gap longer than three seconds')
    mtimes = [t for t, _, _ in moves]
    for r in rows:
        i = bisect.bisect_right(mtimes, r['epoch']) - 1
        position = moves[max(0, i)][1]
        baseline = baseline_stats[position]['mean']
        r.update(position=position, baseline_mbps=baseline, threshold_mbps=.8 * baseline,
                 percent_of_baseline=100*r['aggregate_mbps']/baseline,
                 low=r['aggregate_mbps'] <= .8*baseline,
                 movement_bin=any(r['epoch'] < t < r['epoch']+1 for t in mtimes[1:]))
    anomalies = []
    i = 0
    while i < len(rows):
        if not rows[i]['low']:
            i += 1; continue
        j = i + 1
        while j < len(rows) and rows[j]['low'] and rows[j]['position'] == rows[i]['position']:
            j += 1
        p = rows[i]['position']
        phy = {mac: st.median(v) for mac, v in baseline_phy.get(p, {}).items()}
        candidates, evidence = layer_evidence(rows[i]['epoch'], rows[j-1]['epoch']+1, stations, cross, phy)
        anomalies.append({'start_epoch': rows[i]['epoch'], 'end_epoch': rows[j-1]['epoch']+1,
                          'start_s': i, 'end_s': j, 'position': p, 'duration_s': j-i,
                          'minimum_percent_of_baseline': min(r['percent_of_baseline'] for r in rows[i:j]),
                          'movement_bin': any(r['movement_bin'] for r in rows[i:j]),
                          'candidate_layers': candidates, 'raw_evidence': evidence})
        i = j
    write_csv(output / 'x2_timeseries.csv', rows)
    write_csv(output / 'x2_baselines.csv', [{'position': p, **s} for p, s in baseline_stats.items()])
    write_csv(output / 'x2_anomalies.csv', anomalies)
    write_json(output / 'x2_results.json', {'window': window, 'samples': len(rows), 'baselines': baseline_stats,
               'moves': [{'epoch': t, 'position': p, 'schedule_error_s': t-window['start_epoch']-300*i}
                         for i, (t,p,n) in enumerate(moves)],
               'anomalies': anomalies, 'note': 'Candidate layers are correlations, not causal proof. Movement bins are flagged, retained, and require manual interpretation.'})
    if plot:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(13, 4))
        ax.plot([r['elapsed_s'] for r in rows], [r['aggregate_mbps'] for r in rows], label='A+B received throughput')
        ax.plot([r['elapsed_s'] for r in rows], [r['threshold_mbps'] for r in rows], '--', label='80% of same-position baseline')
        for t, p, _ in moves[1:]:
            ax.axvline(t-window['start_epoch'], color='gray', alpha=.4)
        ax.set(xlabel='Elapsed seconds', ylabel='Mbit/s', xlim=(0,1800)); ax.legend()
        fig.tight_layout(); fig.savefig(output / 'x2.png', dpi=160); plt.close(fig)
    print(f'X-2: all {len(rows)} one-second bins analyzed, {len(anomalies)} low-throughput intervals; output: {output}')
    return rows, anomalies
