"""Read-only repeatable workload sampling; reports are private, not causal proof."""
import argparse
import hashlib
import json
import math
import re
import statistics
from pathlib import Path
from tcl_ui import ADB
from tcl_system import sample, optional

SCHEMA = 1
METRICS = ('available_ram_mib', 'swap_used_mib', 'cpu_busy_percent', 'battery_temperature_c')


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def context(adb):
    boot = optional(adb, 'cat', '/proc/sys/kernel/random/boot_id')
    if not boot or not re.fullmatch(r'[0-9a-fA-F-]{36}', boot):
        boot = None
    raw = optional(adb, 'dumpsys', 'battery') or ''
    power = {}
    for key in ('AC powered', 'USB powered', 'Wireless powered'):
        m = re.findall(r'^\s*' + key + r':\s*(true|false)\s*$', raw, re.M)
        power[key] = m[0] == 'true' if len(m) == 1 else None
    settings = {}
    for namespace, key in [('system', 'screen_brightness'), ('system', 'screen_brightness_mode'),
                           ('system', 'peak_refresh_rate'), ('system', 'min_refresh_rate'),
                           ('global', 'low_power')]:
        v = optional(adb, 'settings', 'get', namespace, key)
        settings[key] = v if v and re.fullmatch(r'\d+(?:\.\d+)?', v) else None
    return {'boot_id': boot, 'power': power, 'settings': settings}


def collect(adb, workload, profile, count=5, seconds=5, progress=lambda *_: None):
    if not isinstance(workload, str) or not workload.strip() or len(workload)>160 or not isinstance(profile,str) or not profile.strip() or len(profile)>160:
        raise ValueError('Enter workload and profile (1–160 characters)')
    if type(count) is not int or not 3 <= count <= 30 or type(seconds) is not int or not 1 <= seconds <= 60:
        raise ValueError('Use 3–30 samples, 1–60 seconds each')
    identity = adb.identity()
    if not identity.get('serial'):
        raise RuntimeError('No device identity')
    start = context(adb)
    rows = []
    for i in range(count):
        progress(i+1, count)
        if adb.identity() != identity:
            raise RuntimeError('Device changed')
        s = sample(adb, seconds)
        rows.append({'uptime_seconds':s['uptime_seconds'], 'interval_seconds':s['interval_seconds'],
                     'available_ram_mib':s['memory_kib']['MemAvailable']/1024,
                     'swap_used_mib':s['memory_kib']['SwapUsed']/1024,
                     'cpu_busy_percent':s['cpu_busy_percent'], 'battery_temperature_c':s['battery_temperature_c']})
    end = context(adb)
    if adb.identity() != identity:
        raise RuntimeError('Device changed')
    return {'schema':SCHEMA, 'workload':workload.strip(), 'profile':profile.strip(),
            'device_token':hashlib.sha256(identity['serial'].encode()).hexdigest(),
            'firmware':identity.get('firmware'), 'count':count, 'seconds':seconds,
            'context_start':start, 'context_end':end, 'samples':rows}


def validate(r):
    if not isinstance(r, dict) or type(r.get('schema')) is not int or r['schema'] != SCHEMA:
        raise ValueError('Invalid benchmark schema')
    if not all(isinstance(r.get(k),str) and r[k].strip() for k in ('device_token','firmware','workload','profile')):
        raise ValueError('Missing identity or workload')
    count, seconds = r.get('count'), r.get('seconds')
    if type(count) is not int or not 3<=count<=30 or type(seconds) is not int or not 1<=seconds<=60:
        raise ValueError('Invalid sample configuration')
    rows=r.get('samples')
    if not isinstance(rows,list) or len(rows)!=count:
        raise ValueError('Incomplete samples')
    for row in rows:
        if not isinstance(row,dict) or not number(row.get('uptime_seconds')) or row['uptime_seconds']<0 or not number(row.get('interval_seconds')) or row['interval_seconds']<=0:
            raise ValueError('Invalid timing')
        for k in METRICS:
            v=row.get(k)
            if v is None and k in ('cpu_busy_percent','battery_temperature_c'): continue
            if not number(v) or (k in METRICS[:3] and v<0) or (k=='cpu_busy_percent' and v>100):
                raise ValueError('Invalid metric '+k)
    if any(b['uptime_seconds']<=a['uptime_seconds'] for a,b in zip(rows,rows[1:])):
        raise ValueError('Non-monotonic uptime')
    for k in ('context_start','context_end'):
        c=r.get(k)
        if not isinstance(c,dict) or not isinstance(c.get('power'),dict) or not isinstance(c.get('settings'),dict):
            raise ValueError('Invalid context')
        boot=c.get('boot_id')
        if boot is not None and (not isinstance(boot,str) or not re.fullmatch(r'[0-9a-fA-F-]{36}',boot)):
            raise ValueError('Invalid boot identity')
        if any(v is not None and type(v) is not bool for v in c['power'].values()):
            raise ValueError('Invalid power state')
        if any(v is not None and not isinstance(v,str) for v in c['settings'].values()):
            raise ValueError('Invalid settings state')
    return r


def stats(rows, key):
    vals=[r[key] for r in rows if number(r.get(key))]
    return {'n':len(vals),'median':round(statistics.median(vals),3),'min':round(min(vals),3),'max':round(max(vals),3)} if vals else None


def compare(before, after):
    a,b=validate(before),validate(after)
    issues=[]
    for k in ('device_token','firmware','workload','count','seconds'):
        if a[k]!=b[k]: issues.append(k+' mismatch')
    if a['profile']==b['profile']: issues.append('No distinct profile labels')
    contexts=[r[k] for r in (a,b) for k in ('context_start','context_end')]
    boot=[c.get('boot_id') for c in contexts]
    if not all(boot) or len(set(boot))!=1: issues.append('Boot identity unavailable or different; reboot confound')
    for kind, keys in [('power',('AC powered','USB powered','Wireless powered')),
                       ('settings',('screen_brightness','screen_brightness_mode','low_power'))]:
        for k in keys:
            vals=[c[kind].get(k) for c in contexts]
            if any(v is None for v in vals) or len({str(v) for v in vals})!=1: issues.append(k+' unknown or changed')
    for k in ('peak_refresh_rate','min_refresh_rate'):
        vals=[c['settings'].get(k) for c in contexts]
        if len({str(v) for v in vals})!=1: issues.append(k+' changed')
    gap=b['samples'][0]['uptime_seconds']-a['samples'][-1]['uptime_seconds']
    if not 0<=gap<=300: issues.append('Capture gap outside 0–300s')
    temps=[row['battery_temperature_c'] for r in (a,b) for row in r['samples']]
    if not all(number(v) for v in temps) or max(temps)-min(temps)>3: issues.append('Temperature unavailable or spread exceeds 3°C')
    for r in (a,b):
        if any(abs(row['interval_seconds']-r['seconds'])>max(1, r['seconds']*.2) for row in r['samples']):
            issues.append('Sampling interval drift'); break
    metrics={}
    for k in METRICS:
        x,y=stats(a['samples'],k),stats(b['samples'],k)
        metrics[k]={'before':x,'after':y,'observed_delta':round(y['median']-x['median'],3) if x and y and x['n']==a['count'] and y['n']==b['count'] else None}
    return {'matched_context':not issues,'issues':issues,'metrics':metrics,
            'interpretation':'Observational medians only; manually matched workload, not causal proof or FPS/startup measurement.'}


def load(path):
    with Path(path).open(encoding='utf-8') as f:
        return validate(json.load(f))


def save_report(path, report):
    # Never replace an existing report or recovery journal.
    with Path(path).open('x',encoding='utf-8') as f:
        json.dump(report,f,indent=2,allow_nan=False)
        f.write('\n')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='mode',required=True)
    c=sub.add_parser('capture'); c.add_argument('--adb',default='adb.exe'); c.add_argument('--workload',required=True); c.add_argument('--profile',required=True); c.add_argument('--count',type=int,default=5); c.add_argument('--seconds',type=int,default=5); c.add_argument('--output',required=True)
    d=sub.add_parser('compare'); d.add_argument('before'); d.add_argument('after')
    a=p.parse_args()
    if a.mode=='capture': save_report(a.output,collect(ADB(a.adb),a.workload,a.profile,a.count,a.seconds))
    else: print(json.dumps(compare(load(a.before),load(a.after)),indent=2))

if __name__=='__main__': main()
