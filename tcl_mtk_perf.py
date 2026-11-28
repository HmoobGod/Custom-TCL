"""MT8786 read-only probe and reversible package-specific GPU overlay trial.
Uses documented device_config game_overlay, never GameManager set/reset.
Includes Gemini PR11 independent-review hardening:
- Pre-journal validation of restorable original_mode in preview_gpu_intervention
- Bounded read-only settle polling for asynchronous DeviceConfig propagation
- Real Android 14 device_config list/get CRLF, blank-line, and unrelated-key grammar
- Strict baseline mode-map schema validation on journal restore
"""
import argparse
import json
import re
import time
from pathlib import Path

from tcl_optimize import archive
from tcl_profiles import GAMES, MODES, game_package, game_status
from tcl_system import optional
from tcl_ui import ADB, lock, save

DOWNSCALES = ('0.9', '0.8', '0.7')
FPS_CAPS = (30, 45, 60, 90)
THERMAL_LEVELS = {
    '0': 'NONE',
    '1': 'LIGHT',
    '2': 'MODERATE',
    '3': 'SEVERE',
    '4': 'CRITICAL',
    '5': 'EMERGENCY',
    '6': 'SHUTDOWN',
}
SAFE_THERMAL_STATUSES = frozenset(('NONE', 'LIGHT'))
SETTLE_ATTEMPTS = 5
SETTLE_DELAY_SEC = 0.1
_ADB_ERR_RE = re.compile(r'permission denial|permission denied|can.t find service|unknown command|error:|exception', re.I)


def parse_thermal_status(raw):
    """Strictly parse current thermal status from `dumpsys thermalservice`.

    Evaluates numeric and named status lines in a single pass so contradictory
    entries (e.g. `Current Status: 0` alongside `Current Status: SEVERE`) fail closed.
    """
    text = raw or ''
    if not text or re.search(r'permission denial|permission denied|can.t find service|error:', text, re.I):
        raise RuntimeError('Thermal service unavailable')
    matches = re.findall(
        r'^\s*Current Status:\s*([0-6]|NONE|LIGHT|MODERATE|SEVERE|CRITICAL|EMERGENCY|SHUTDOWN)\s*$',
        text,
        re.M,
    )
    if len(matches) != 1:
        raise RuntimeError('Missing, duplicate, or contradictory thermal status')
    token = matches[0]
    return THERMAL_LEVELS.get(token, token)


def parse_fixed_perf_state(raw):
    """Strictly parse `mFixedPerformanceModeEnabled` from `dumpsys power` (read-only)."""
    text = raw or ''
    if not text or re.search(r'permission denial|permission denied|can.t find service|error:', text, re.I):
        raise RuntimeError('Power service unavailable')
    matches = re.findall(r'\bmFixedPerformanceModeEnabled=(true|false)\b', text)
    if len(matches) != 1:
        raise RuntimeError('Missing or ambiguous mFixedPerformanceModeEnabled in dumpsys power')
    return matches[0] == 'true'


def parse_refresh_rates(raw):
    """Extract sorted unique integer refresh rates (Hz) from `dumpsys display`."""
    text = raw or ''
    found = set()
    for val in re.findall(r'\bfps=([0-9]+(?:\.[0-9]+)?)\b', text):
        hz = int(round(float(val)))
        if 24 <= hz <= 240:
            found.add(hz)
    return sorted(found)


def valid_fps_caps(refresh_rates):
    """Return supported FPS caps that cleanly divide a known panel refresh rate.

    Returns `[]` when display refresh rates are unknown/empty (fail closed).
    """
    if not refresh_rates:
        return []
    return [fps for fps in FPS_CAPS if any(hz >= fps and hz % fps == 0 for hz in refresh_rates)]


def pin_game_package(adb, package):
    """Establish exact per-user package identity (uid, version, path, installed, enabled)."""
    game_package(package)
    raw = adb.run('shell', 'pm', 'list', 'packages', '-U', '--user', '0')
    rows = [re.fullmatch(r'package:([A-Za-z0-9_.]+)\s+uid:(\d+)', x.strip()) for x in raw.splitlines() if x.strip()]
    if not rows or not all(rows):
        raise RuntimeError('Package UID inventory unavailable')
    pairs = [(m[1], int(m[2])) for m in rows]
    if len({k for k, _ in pairs}) != len(pairs):
        raise RuntimeError('Duplicate package inventory entry')
    uids = [u for k, u in pairs if k == package]
    if len(uids) != 1 or not 10000 <= uids[0] <= 19999 or sum(u == uids[0] for _, u in pairs) != 1:
        raise RuntimeError('Target game package missing or non-app UID')
    dump = adb.run('shell', 'dumpsys', 'package', package)
    if len(re.findall(r'^\s*Package \[' + re.escape(package) + r'\]\s*\(', dump, re.M)) != 1:
        raise RuntimeError('Ambiguous package header')
    paths = re.findall(r'^\s*codePath=(\S+)\s*$', dump, re.M)
    versions = re.findall(r'^\s*versionCode=(\d+)(?:\s.*)?$', dump, re.M)
    if len(paths) != 1 or len(versions) != 1:
        raise RuntimeError('Package path/version not established')
    user = re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)', dump, re.M)
    if len(user) != 1:
        raise RuntimeError('Ambiguous primary user state')
    installed = re.findall(r'\binstalled=(true|false)\b', user[0])
    enabled = re.findall(r'\benabled=([0-4])\b', user[0])
    if (
        installed != ['true']
        or len(enabled) != 1
        or int(enabled[0]) not in (0, 1)
        or re.findall(r'\bhidden=(true|false)\b', user[0]) != ['false']
        or re.findall(r'\bsuspended=(true|false)\b', user[0]) != ['false']
    ):
        raise RuntimeError('Target game package not installed or disabled')
    return {'uid': uids[0], 'version': versions[0], 'path': paths[0], 'enabled': int(enabled[0])}


def parse_game_config(raw, package):
    """Parse complete effective config from AOSP list-configs, not override provenance.

    Only a positive package-scoped absence or a complete recognized mode map is
    accepted. An omitted row, error, unknown field or malformed map is unknown.
    """
    game_package(package)
    prefix = package + ' interventions:'
    lines = [line.strip() for line in (raw or '').splitlines() if line.strip()]
    if lines == ['No interventions found for ' + package] or lines == [prefix, 'No intervention found for package ' + package]:
        return {}
    if len(lines) != 2 or lines[0] != prefix:
        raise RuntimeError('Missing or unrecognized effective GPU configuration')
    match = re.fullmatch(r'\[Name:' + re.escape(package) + r' Modes: \{(.*)\}\]', lines[1])
    if not match:
        raise RuntimeError('Unknown GPU mode map')
    result = {}
    rest = match[1]
    row = re.compile(
        r'([1-4])=\[Game Mode:([1-4]),Scaling:(-1\.0|[01]\.\d+),Use Angle:(true|false),Fps:(\d*),Loading Boost Duration:(-?\d+)\]'
    )
    while rest:
        m = row.match(rest)
        if not m or m[1] != m[2] or m[1] in result:
            raise RuntimeError('Unknown or duplicate GPU mode fields')
        result[m[1]] = {'scale': m[3], 'angle': m[4], 'fps': m[5], 'boost': m[6]}
        rest = rest[m.end():]
        if rest:
            if not rest.startswith(', ') or len(rest) == 2:
                raise RuntimeError('Malformed GPU map')
            rest = rest[2:]
    return result


def overlay_key(adb, p):
    """Read exact key and cross-check against namespace inventory (no raw writes)."""
    game_package(p)
    raw = adb.run('shell', 'device_config', 'list', 'game_overlay')
    if not isinstance(raw, str) or _ADB_ERR_RE.search(raw):
        raise RuntimeError('Unrecognized game_overlay inventory')
    rows = {}
    for line in (raw or '').splitlines():
        cleaned = line.rstrip('\r')
        if not cleaned.strip():
            continue
        k, sep, v = cleaned.partition('=')
        if not sep or not k or any(ch.isspace() for ch in k) or k in rows:
            raise RuntimeError('Unrecognized game_overlay inventory')
        rows[k] = v
    raw_val = adb.run('shell', 'device_config', 'get', 'game_overlay', p)
    if not isinstance(raw_val, str) or _ADB_ERR_RE.search(raw_val):
        raise RuntimeError('Overlay key readback unavailable or inconsistent')
    value = (raw_val or '').rstrip('\r\n')
    if p not in rows and value == 'null':
        return None
    if p in rows and value == rows[p]:
        return value
    raise RuntimeError('Overlay key readback unavailable or inconsistent')


def single_user(adb):
    # game_overlay is device-wide, so do not modify on multi-user/profile devices.
    raw = adb.run('shell', 'pm', 'list', 'users')
    lines = [x.strip() for x in (raw or '').splitlines() if x.strip()]
    if len(lines) != 2 or lines[0] != 'Users:' or not re.fullmatch(r'UserInfo\{0:[^{}:\r\n]+:[0-9a-fA-F]+\} running', lines[1]):
        raise RuntimeError('Single running primary user not established')


def snapshot(adb, p):
    dev = adb.identity()
    single_user(adb)
    pin = pin_game_package(adb, p)
    key = overlay_key(adb, p)
    cfg = parse_game_config(adb.run('shell', 'cmd', 'game', 'list-configs', p), p)
    mode = game_status(adb, p)
    single_user(adb)
    if adb.identity() != dev or pin_game_package(adb, p) != pin or overlay_key(adb, p) != key:
        raise RuntimeError('Device, package or overlay changed during readback')
    return {'device': dev, 'pin': pin, 'key': key, 'config': cfg, 'mode': mode['current'], 'supported': mode['supported']}


def target_key(scale):
    if scale not in DOWNSCALES:
        raise ValueError('Invalid GPU scale')
    return 'mode=2,downscaleFactor=' + scale


def expected_config(d):
    return {**d['baseline'], '2': {'scale': d['scale'], 'angle': 'false', 'fps': '', 'boost': '-1'}}


def _validate_baseline_map(baseline):
    if not isinstance(baseline, dict) or '2' in baseline:
        return False
    for mode_id, cfg in baseline.items():
        if mode_id not in ('1', '3', '4') or not isinstance(cfg, dict):
            return False
        if set(cfg) != {'scale', 'angle', 'fps', 'boost'} or not all(isinstance(v, str) for v in cfg.values()):
            return False
    return True


def _read_cpufreq_clusters(adb):
    clusters = {}
    paths = optional(adb, 'ls', '/sys/devices/system/cpu/cpufreq') or ''
    for policy in sorted(set(paths.split())):
        if not re.fullmatch(r'policy\d{1,3}', policy):
            continue
        base = f'/sys/devices/system/cpu/cpufreq/{policy}/'
        cpus = optional(adb, 'cat', base + 'related_cpus')
        gov = optional(adb, 'cat', base + 'scaling_governor')
        avail_gov = optional(adb, 'cat', base + 'scaling_available_governors')
        row = {
            'related_cpus': cpus.strip() if cpus else None,
            'governor': gov.strip() if gov and re.fullmatch(r'[a-zA-Z0-9_-]+', gov.strip()) else None,
            'available_governors': avail_gov.split() if avail_gov else None,
        }
        for key in ('scaling_min_freq', 'scaling_cur_freq', 'scaling_max_freq', 'cpuinfo_max_freq'):
            v = optional(adb, 'cat', base + key)
            row[key + '_khz'] = int(v) if v and re.fullmatch(r'\d+', v.strip()) else None
        clusters[policy] = row
    return clusters


def _read_gpu_info(adb):
    gpu_dump = optional(adb, 'dumpsys', 'gpu') or ''
    gles = re.search(r'GLES:\s*([^\r\n]+)', gpu_dump)
    vulkan = re.search(r'Vulkan[^\r\n]*', gpu_dump)
    angle = re.search(r'ANGLE[^\r\n]*', gpu_dump, re.I)
    devfreq_raw = optional(adb, 'ls', '/sys/class/devfreq') or ''
    devfreq = sorted(n for n in set(devfreq_raw.split()) if re.fullmatch(r'[A-Za-z0-9_.:-]+', n))
    ged_enabled = optional(adb, 'cat', '/sys/module/ged/parameters/gx_game_mode')
    return {
        'gles_line': gles.group(1).strip() if gles else None,
        'vulkan_line': vulkan.group(0).strip() if vulkan else None,
        'angle_line': angle.group(0).strip() if angle else None,
        'devfreq_nodes': devfreq if devfreq_raw else None,
        'ged_gx_game_mode_readable': ged_enabled.strip() if ged_enabled and re.fullmatch(r'-?\d+', ged_enabled.strip()) else None,
    }


def probe_mt8786(adb, packages=GAMES):
    """Read-only MediaTek MT8786V/N CPU/GPU & Android 14 firmware compatibility audit.

    Missing readings are reported as `None` (unknown), never as `False` or proof of support.
    """
    ident = adb.identity()
    for p in packages:
        game_package(p)
    platform = (optional(adb, 'getprop', 'ro.board.platform') or '').strip() or None
    hardware = (optional(adb, 'getprop', 'ro.hardware') or '').strip() or None
    soc_model = (optional(adb, 'getprop', 'ro.soc.model') or '').strip() or None
    clusters = _read_cpufreq_clusters(adb)
    gpu = _read_gpu_info(adb)

    thermal_raw = optional(adb, 'dumpsys', 'thermalservice') or ''
    try:
        thermal_status = parse_thermal_status(thermal_raw)
    except RuntimeError:
        thermal_status = None

    power_raw = optional(adb, 'dumpsys', 'power') or ''
    try:
        fixed_perf_enabled = parse_fixed_perf_state(power_raw)
    except RuntimeError:
        fixed_perf_enabled = None

    display_raw = optional(adb, 'dumpsys', 'display') or ''
    refresh_rates = parse_refresh_rates(display_raw) if display_raw else None

    services_raw = optional(adb, 'service', 'list')
    service_hints = {
        'mtkpower_service_listed': ('mtkpower' in services_raw.lower()) if services_raw else None,
        'game_service_listed': ('game' in services_raw.lower()) if services_raw else None,
        'note': 'Service-list presence is a hint only, not confirmed HAL mode support.',
    }

    game_compat = {}
    for p in packages:
        try:
            st = game_status(adb, p)
            game_compat[p] = {'supported': True, 'current': st['current'], 'modes': st['supported']}
        except Exception as exc:
            game_compat[p] = {'supported': None, 'reason': str(exc)}

    if adb.identity() != ident:
        raise RuntimeError('Device changed')

    return {
        'device': ident,
        'soc': {'platform': platform, 'hardware': hardware, 'soc_model': soc_model},
        'cpu_clusters': clusters or None,
        'gpu': gpu,
        'display_refresh_rates_hz': refresh_rates,
        'valid_fps_caps': valid_fps_caps(refresh_rates) if refresh_rates else [],
        'thermal_status': thermal_status,
        'fixed_performance_mode_enabled': fixed_perf_enabled,
        'fixed_performance_note': 'Read-only observation; Android FIXED_PERFORMANCE is for repeatable benchmarking, not daily max-speed use.',
        'service_hints': service_hints,
        'game_mode_compatibility': game_compat,
        'note': 'Read-only MT8786 CPU/GPU firmware compatibility audit; zero device mutations performed.',
    }


def preview_gpu_intervention(adb, package, downscale='0.8'):
    game_package(package)
    target_key(downscale)
    st = snapshot(adb, package)
    if st['key'] is not None or '2' in st['config']:
        raise RuntimeError('Existing overlay or performance configuration; preserve')
    if st['mode'] not in MODES or st['mode'] not in st['supported']:
        raise RuntimeError('Original game mode unsupported or not restorable; preserve')
    return {
        'schema': 'gpu-overlay-1',
        'device': st['device'],
        'package': package,
        'pin': st['pin'],
        'original_mode': st['mode'],
        'baseline': st['config'],
        'scale': downscale,
    }


def checked(adb, d):
    st = snapshot(adb, d['package'])
    if st['device'] != d['device'] or st['pin'] != d['pin']:
        raise RuntimeError('Device/package changed; journal retained')
    if st['mode'] not in (d['original_mode'], 'performance') or d['original_mode'] not in st['supported']:
        raise RuntimeError('External mode change or original unavailable; journal retained')
    if st['key'] not in (None, target_key(d['scale'])) or st['config'] not in (d['baseline'], expected_config(d)):
        raise RuntimeError('External config change; journal retained')
    return st


def stable(adb, d):
    st = checked(adb, d)
    if checked(adb, d) != st:
        raise RuntimeError('State changed; journal retained')
    return st


def wait_settled(adb, d, predicate, attempts=SETTLE_ATTEMPTS, delay=SETTLE_DELAY_SEC, sleep=time.sleep):
    """Bounded read-only settle wait for asynchronous DeviceConfig propagation.

    Never retries writes; raises immediately on readback/ownership errors and
    verifies back-to-back stability once `predicate(st)` becomes True.
    """
    for i in range(max(1, attempts)):
        st = checked(adb, d)
        if predicate(st):
            if checked(adb, d) == st:
                return st
        if i + 1 < attempts and delay > 0:
            sleep(delay)
    raise RuntimeError("GPU configuration did not settle; journal retained")


def apply_gpu_intervention(adb, journal, package, downscale='0.8'):
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing GPU journal; restore first')
        d = preview_gpu_intervention(adb, package, downscale)
        save(journal, d)
        if preview_gpu_intervention(adb, package, downscale) != d:
            raise RuntimeError('Preview changed; journal retained')
        before = stable(adb, d)
        if before['key'] is not None or before['config'] != d['baseline'] or before['mode'] != d['original_mode']:
            raise RuntimeError('Original state changed; journal retained')
        key = target_key(downscale)
        exp_cfg = expected_config(d)
        adb.run('shell', 'device_config', 'put', 'game_overlay', package, key)
        after = wait_settled(
            adb,
            d,
            lambda st: st['key'] == key and st['config'] == exp_cfg and st['mode'] == d['original_mode'] and 'performance' in st['supported'],
        )
        if after['key'] != key or after['config'] != exp_cfg or after['mode'] != d['original_mode'] or 'performance' not in after['supported']:
            raise RuntimeError('Overlay not positively effective; journal retained. Restore after config settles.')
        if after['mode'] != 'performance':
            adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', 'performance', package)
        final = wait_settled(
            adb,
            d,
            lambda st: st['key'] == key and st['config'] == exp_cfg and st['mode'] == 'performance',
        )
        if final['key'] != key or final['config'] != exp_cfg or final['mode'] != 'performance':
            raise RuntimeError('GPU config readback failed; journal retained')
        return {
            'changed': True,
            'package': package,
            'scale': downscale,
            'readback': final['config'],
            'note': 'Effective configuration verified; restart game manually. Actual rendering and speed unmeasured.',
        }


def restore_gpu_intervention(adb, journal):
    with lock(journal):
        try:
            d = json.loads(journal.read_text(encoding='utf-8'))
        except Exception as exc:
            raise RuntimeError('Unsupported or invalid GPU journal; preserve for manual review') from exc
        if (
            not isinstance(d, dict)
            or set(d) != {'schema', 'device', 'package', 'pin', 'original_mode', 'baseline', 'scale'}
            or d['schema'] != 'gpu-overlay-1'
        ):
            raise RuntimeError('Unsupported or invalid GPU journal; preserve for manual review')
        p = game_package(d['package'])
        key = target_key(d['scale'])
        orig = d['original_mode']
        if orig not in MODES or not _validate_baseline_map(d['baseline']):
            raise RuntimeError('Invalid original config')
        # Resume an interrupted delete only after positive baseline readback.
        st = wait_settled(adb, d, lambda s: (s['key'] == key and
            (s['mode'] == orig or s['config'] == expected_config(d))) or
            (s['key'] is None and s['mode'] == orig and s['config'] == d['baseline']))
        if st['key'] is None:
            if st['mode'] != orig or st['config'] != d['baseline']:
                raise RuntimeError('Missing key but original state not verified; journal retained')
        else:
            if st['mode'] != orig:
                if st['config'] != expected_config(d):
                    raise RuntimeError('GPU ownership uncertain; journal retained')
                adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', orig, p)
                st = wait_settled(adb, d, lambda s: s['mode'] == orig and s['key'] == key and s['config'] == expected_config(d))
                if st['mode'] != orig or st['key'] != key:
                    raise RuntimeError('Mode or overlay changed; journal retained')
            adb.run('shell', 'device_config', 'delete', 'game_overlay', p)
            final = wait_settled(
                adb,
                d,
                lambda s: s['key'] is None and s['mode'] == orig and s['config'] == d['baseline'],
            )
            if final['key'] is not None or final['mode'] != orig or final['config'] != d['baseline']:
                raise RuntimeError('Original config not positively restored; journal retained')
        return {'restored': True, 'package': p, 'mode': orig, 'archive': archive(journal)}


def gpu_operation(adb, folder, action, package=None, downscale='0.8'):
    if action not in ('apply', 'restore'):
        raise ValueError('Unknown GPU intervention action')
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    j = folder / 'TCL-gpu-intervention-restore.json'
    with lock(folder / 'TCL-gui-operation.json'):
        if (folder / 'TCL-game-restore.json').exists():
            raise RuntimeError('Restore separate Game Mode profile before GPU intervention changes')
        return restore_gpu_intervention(adb, j) if action == 'restore' else apply_gpu_intervention(adb, j, package, downscale)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('probe', 'gpu-preview', 'gpu-apply', 'gpu-restore'))
    p.add_argument('--adb', default='adb.exe')
    p.add_argument('--package', choices=GAMES, default=GAMES[0])
    p.add_argument('--downscale', choices=DOWNSCALES, default='0.8')
    p.add_argument('--confirm', action='store_true')
    a = p.parse_args()
    if a.action in ('gpu-apply', 'gpu-restore') and not a.confirm:
        p.error('Explicit --confirm required')
    adb = ADB(a.adb)
    folder = Path.home() / '.custom-tcl'
    if a.action == 'probe':
        res = probe_mt8786(adb)
    elif a.action == 'gpu-preview':
        res = preview_gpu_intervention(adb, a.package, a.downscale)
    elif a.action == 'gpu-apply':
        res = gpu_operation(adb, folder, 'apply', a.package, a.downscale)
    else:
        res = gpu_operation(adb, folder, 'restore')
    print(json.dumps(res, indent=2))


if __name__ == '__main__':
    main()
