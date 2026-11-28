"""Reversible approved-app debloat and read-only performance sampling."""
import argparse
import json
import re
import time
from pathlib import Path
from tcl_ui import ADB, lock, save

APPROVED = frozenset(('com.google.android.apps.books', 'com.google.android.videos',
                      'com.google.android.apps.tachyon', 'com.google.android.apps.chromecast.app'))
# Manufacturer candidates are observation-only until dependencies are understood.
OBSERVE = ('com.tct.onetouchbooster', 'com.tcl.guard', 'com.tct.aio',
           'com.tcl.ttvs', 'com.tct.smart.nps', 'com.tct.smart.aota',
           'com.tct.systemservice', 'com.tct.reducesar', 'com.tcl.tclmsgproxy')

def approved(packages):
    if not packages or len(set(packages)) != len(packages) or not set(packages) <= APPROVED:
        raise ValueError('Only explicitly approved packages; no duplicates')


def package_state(adb, package):
    if package not in APPROVED and package not in OBSERVE:
        raise ValueError('Package outside reviewed list')
    dump = adb.run('shell', 'dumpsys', 'package', package)
    rows = re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)', dump, re.M)
    if len(rows) != 1:
        raise RuntimeError('Missing or ambiguous package state')
    installed = re.findall(r'\binstalled=(true|false)\b', rows[0])
    enabled = re.findall(r'\benabled=([0-4])\b', rows[0])
    if installed != ['true'] or len(enabled) != 1:
        raise RuntimeError('Package not installed or state unknown')
    return int(enabled[0])


def set_state(adb, package, state):
    approved([package])
    commands = {0: 'default-state', 1: 'enable', 3: 'disable-user'}
    if type(state) is not int or state not in commands:
        raise ValueError('Unsupported state')
    adb.identity()
    adb.run('shell', 'pm', commands[state], '--user', '0', package)
    if package_state(adb, package) != state:
        raise RuntimeError('Package readback mismatch; journal retained')


def apply(adb, journal, packages):
    approved(packages)
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing package journal; restore first')
        identity = adb.identity()
        original = {p: package_state(adb, p) for p in packages}
        if any(v not in (0, 1, 3) for v in original.values()):
            raise RuntimeError('Unexpected enabled state; no changes')
        original = {p: v for p, v in original.items() if v != 3}
        if not original:
            return {}
        save(journal, {'schema': 1, 'device': identity, 'original': original})
        for package, state in original.items():
            if adb.identity() != identity or package_state(adb, package) != state:
                raise RuntimeError('Device/state changed; journal retained')
            set_state(adb, package, 3)
        return original


def restore(adb, journal):
    with lock(journal):
        data = json.loads(journal.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or set(data) != {'schema', 'device', 'original'} or type(data['schema']) is not int or data['schema'] != 1 or data['device'] != adb.identity():
            raise RuntimeError('Invalid package journal/device')
        original = data['original']
        if not isinstance(original, dict):
            raise RuntimeError('Invalid package journal')
        approved(list(original))
        if any(type(v) is not int or v not in (0, 1) for v in original.values()):
            raise RuntimeError('Invalid original states')
        if any(package_state(adb, p) not in (v, 3) for p, v in original.items()):
            raise RuntimeError('External change; journal retained')
        archive = journal.with_suffix(journal.suffix + '.restored')
        if archive.exists():
            raise RuntimeError('Archive exists; preserve separately')
        for p, v in original.items():
            if adb.identity() != data['device']:
                raise RuntimeError('Device changed')
            now = package_state(adb, p)
            if now == v:
                continue
            if now != 3:
                raise RuntimeError('External change; journal retained')
            set_state(adb, p, v)
        if any(package_state(adb, p) != v for p, v in original.items()):
            raise RuntimeError('Final restore readback mismatch')
        journal.rename(archive)


def memory(text):
    keys = ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree')
    result = {}
    for key in keys:
        rows = re.findall(r'^' + key + r':\s*(\d+)\s+kB\s*$', text, re.M)
        if len(rows) != 1:
            raise ValueError('Missing or duplicate memory field: ' + key)
        result[key] = int(rows[0])
    if result['MemAvailable'] > result['MemTotal'] or result['SwapFree'] > result['SwapTotal']:
        raise ValueError('Inconsistent memory counters')
    result['SwapUsed'] = result['SwapTotal'] - result['SwapFree']
    return result


def cpu_ticks(text):
    rows = re.findall(r'^cpu\s+([0-9 ]+)$', text, re.M)
    if len(rows) != 1:
        raise ValueError('Missing aggregate CPU row')
    values = list(map(int, rows[0].split()))
    if len(values) < 8:
        raise ValueError('Incomplete CPU counters')
    return sum(values[:8]), values[3] + values[4]


def cpu_percent(before, after):
    total, idle = after[0] - before[0], after[1] - before[1]
    if total <= 0 or not 0 <= idle <= total:
        raise ValueError('CPU counters reset or invalid')
    return round(100 * (total - idle) / total, 2)


def optional(adb, *args):
    try:
        return adb.run('shell', *args)
    except Exception:
        return None


def sample(adb, seconds=5):
    if not 1 <= seconds <= 60:
        raise ValueError('Sampling interval must be 1-60 seconds')
    identity = adb.identity()
    start = time.monotonic()
    before = optional(adb, 'cat', '/proc/stat')
    time.sleep(seconds)
    after = optional(adb, 'cat', '/proc/stat')
    elapsed = round(time.monotonic() - start, 3)
    busy = None
    if before and after:
        try:
            busy = cpu_percent(cpu_ticks(before), cpu_ticks(after))
        except ValueError:
            pass  # inaccessible/invalid counters must not be interpreted as zero
    result = {'interval_seconds': elapsed, 'cpu_busy_percent': busy,
              'memory_kib': memory(adb.run('shell', 'cat', '/proc/meminfo'))}
    uptime = adb.run('shell', 'cat', '/proc/uptime').split()[0]
    result['uptime_seconds'] = float(uptime)
    battery = optional(adb, 'dumpsys', 'battery') or ''
    match = re.search(r'^\s*temperature:\s*(-?\d+)\s*$', battery, re.M)
    result['battery_temperature_c'] = int(match[1]) / 10 if match else None
    result['cpu_policies'] = {}
    paths = optional(adb, 'ls', '/sys/devices/system/cpu/cpufreq') or ''
    for policy in sorted(set(paths.split())):
        if not re.fullmatch(r'policy\d{1,3}', policy):
            continue
        base = '/sys/devices/system/cpu/cpufreq/' + policy + '/'
        fields = {}
        for key in ('scaling_cur_freq', 'scaling_min_freq', 'scaling_max_freq', 'cpuinfo_max_freq'):
            value = optional(adb, 'cat', base + key)
            fields[key + '_khz'] = int(value) if value and re.fullmatch(r'\d+', value) else None
        governor = optional(adb, 'cat', base + 'scaling_governor')
        fields['governor'] = governor if governor and re.fullmatch(r'[a-zA-Z0-9_-]+', governor) else None
        result['cpu_policies'][policy] = fields
    result['devfreq'] = {}
    paths = optional(adb, 'ls', '/sys/class/devfreq') or ''
    for name in sorted(set(paths.split())):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}', name) or '..' in name:
            continue
        fields = {}
        for key in ('cur_freq', 'min_freq', 'max_freq'):
            value = optional(adb, 'cat', '/sys/class/devfreq/' + name + '/' + key)
            fields[key + '_reported'] = int(value) if value and re.fullmatch(r'\d+', value) else None
        result['devfreq'][name] = fields
    if adb.identity() != identity:
        raise RuntimeError('Device changed during sample')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('preview', 'apply', 'restore', 'sample'), nargs='?', default='preview')
    parser.add_argument('--adb', default='adb.exe')
    parser.add_argument('--journal', type=Path, default=Path('TCL-packages-r2.json'))
    parser.add_argument('--packages', nargs='+', choices=sorted(APPROVED))
    parser.add_argument('--seconds', type=int, default=5)
    parser.add_argument('--confirm', action='store_true')
    args = parser.parse_args()
    if args.mode in ('apply', 'restore') and not args.confirm:
        parser.error('Explicit --confirm required')
    if args.mode == 'apply' and not args.packages:
        parser.error('Select approved packages explicitly')
    adb = ADB(args.adb)
    if args.mode == 'sample':
        print(json.dumps(sample(adb, args.seconds), indent=2))
    elif args.mode == 'preview':
        result = {}
        for p in sorted(APPROVED) + list(OBSERVE):
            try:
                result[p] = {'state': package_state(adb, p), 'approved': p in APPROVED}
            except RuntimeError:
                result[p] = {'state': None, 'approved': p in APPROVED}
        print(json.dumps(result, indent=2))
    elif args.mode == 'apply':
        print('Changed:', list(apply(adb, args.journal, args.packages)))
    else:
        restore(adb, args.journal)
        print('Original package states verified')


if __name__ == '__main__':
    main()
