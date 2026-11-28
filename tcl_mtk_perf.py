"""MediaTek MT8786V/N (Helio G80 / Mali-G52 MC2) GPU backbuffer downscale intervention
and read-only Android 14 (8188X / 8REI) firmware compatibility audit.

Corrected per independent review (12lCIDTCZRV2B6ngYD9QDTlkslFoviRSO):
- Prioritizes genuine, reversible Android 14 GPU backbuffer resolution downscaling
  (`cmd game set --mode performance --downscale <0.9|0.8|0.7> --user 0 <pkg>`)
  without automatic FPS capping and without indefinite global Fixed-Performance mode.
- Pins exact per-user package identity (`uid`, `version`, `path`, `installed`, `enabled`).
- Uses exact package-boundary and mode-scoped (`performance`) `dumpsys game` parsing
  (never matches package substrings or conflates multiple modes).
- Refuses to overwrite any preexisting `performance`-mode override whose provenance
  cannot be proven; requires positive non-None downscale readback on `apply`.
- Uses mode-scoped `cmd game reset --mode performance --user 0 <pkg>` on restore
  (never unscoped reset), refuses to overwrite external intervention edits, and
  verifies both mode restoration and intervention absence before archiving.
- `parse_thermal_status` parses numeric and named statuses in a single pass and fails
  closed on contradictory or duplicate lines; `valid_fps_caps([])` returns `[]`.
- Read-only `probe_mt8786` reports missing readings as `None` (unknown) and HAL
  service-list matches as hints rather than confirmed capability.
"""
import argparse
import json
import re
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
    if len(uids) != 1 or not 10000 <= uids[0] <= 19999:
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
    if installed != ['true'] or len(enabled) != 1 or int(enabled[0]) not in (0, 1):
        raise RuntimeError('Target game package not installed or disabled')
    return {'uid': uids[0], 'version': versions[0], 'path': paths[0]}


def parse_game_config(raw, package):
    """Strictly parse `performance`-mode override for exact `package` from `dumpsys game`.

    - Rejects missing/error output or output without a `GameManagerService` header.
    - Matches exact package token boundaries (never matches package substrings).
    - Isolates `mode=performance` / `mode=2` entries from `standard`/`battery` entries.
    """
    text = raw or ''
    if not text or re.search(r'permission denial|permission denied|can.t find service|error:', text, re.I):
        raise RuntimeError('Game service unavailable')
    if not re.search(r'GameManagerService|Game Mode', text, re.I):
        raise RuntimeError('Unrecognized dumpsys game output')

    boundary = re.compile(r'(?<![A-Za-z0-9_.])' + re.escape(package) + r'(?![A-Za-z0-9_.])')
    matched_lines = [line.strip() for line in text.splitlines() if boundary.search(line)]

    perf_downscales = []
    perf_fps = []
    other_mode_overrides = False

    for line in matched_lines:
        is_perf = bool(re.search(r'\bmode=(?:performance|2)\b', line, re.I))
        is_other = bool(re.search(r'\bmode=(?:standard|battery|1|3|0)\b', line, re.I))
        dm = re.findall(r'\bdownscaleFactor=([0-9]+(?:\.[0-9]+)?)\b', line)
        fm = re.findall(r'\bfps=([0-9]+)\b', line)
        if is_perf:
            perf_downscales.extend(dm)
            perf_fps.extend(int(v) for v in fm if int(v) > 0)
        elif is_other and (dm or fm):
            other_mode_overrides = True
        elif dm or fm:
            # Override on exact package line without explicit mode label: ambiguous -> fail closed.
            raise RuntimeError('Ambiguous un-scoped game override line in dumpsys game')

    if len(perf_downscales) > 1 or len(perf_fps) > 1:
        raise RuntimeError('Duplicate performance-mode override entries in dumpsys game')

    return {
        'matched_lines': len(matched_lines),
        'performance_downscale': perf_downscales[0] if perf_downscales else None,
        'performance_fps': perf_fps[0] if perf_fps else None,
        'other_mode_overrides': other_mode_overrides,
    }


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
    """Read-only preview for Android 14 GPU backbuffer resolution downscaling (no FPS cap).

    Refuses if a preexisting `performance`-mode override is already present.
    """
    game_package(package)
    if downscale not in DOWNSCALES:
        raise ValueError('Select conservative GPU downscale factor: ' + ', '.join(DOWNSCALES))
    ident = adb.identity()
    pin = pin_game_package(adb, package)
    st = game_status(adb, package)
    if 'performance' not in st['supported']:
        raise RuntimeError('Performance Game Mode unsupported for package on this firmware')
    cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), package)
    if cfg['performance_downscale'] is not None or cfg['performance_fps'] is not None:
        raise RuntimeError('Preexisting performance-mode override present; preserve existing configuration')
    if adb.identity() != ident:
        raise RuntimeError('Device changed')
    return {
        'device': ident,
        'package': package,
        'pin': pin,
        'original_mode': st['current'],
        'supported_modes': st['supported'],
        'original_performance_override': None,
        'target': {'mode': 'performance', 'downscale': downscale},
        'note': (
            'Android 14 Game Mode GPU backbuffer downscale only (no FPS cap). '
            'Restart target game after applying; actual GPU benefit depends on app/OEM support. '
            'Reversible via mode-scoped cmd game reset --mode performance + mode restore.'
        ),
    }


def apply_gpu_intervention(adb, journal, package, downscale='0.8'):
    """Apply GPU backbuffer downscale with pre-write journal and positive readback verification."""
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing GPU intervention journal; restore first')
        info = preview_gpu_intervention(adb, package, downscale)
        ident = info['device']
        pin = info['pin']
        payload = {
            'schema': 'gpu-int-2',
            'device': ident,
            'package': package,
            'pin': pin,
            'original_mode': info['original_mode'],
            'original_performance_override': None,
            'target': info['target'],
        }
        save(journal, payload)
        if preview_gpu_intervention(adb, package, downscale) != info:
            raise RuntimeError('State changed; journal retained')
        adb.run('shell', 'cmd', 'game', 'set', '--mode', 'performance', '--downscale', downscale, '--user', '0', package)
        if adb.identity() != ident or pin_game_package(adb, package) != pin:
            raise RuntimeError('Device or package identity changed after game set; journal retained')
        adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', 'performance', package)
        after_mode = game_status(adb, package)['current']
        after_cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), package)
        if adb.identity() != ident or pin_game_package(adb, package) != pin:
            raise RuntimeError('Device or package identity changed during readback; journal retained')
        if after_mode != 'performance':
            raise RuntimeError('Game mode readback failed; journal retained')
        # Require positive non-None downscale readback matching exact target, and no unexpected FPS cap.
        if after_cfg['performance_downscale'] is None or float(after_cfg['performance_downscale']) != float(downscale):
            raise RuntimeError('Positive GPU downscale readback missing or mismatched; journal retained')
        if after_cfg['performance_fps'] is not None:
            raise RuntimeError('Unexpected FPS override observed during readback; journal retained')
        return {
            'changed': True,
            'package': package,
            'original_mode': info['original_mode'],
            'target': info['target'],
            'readback': {'mode': after_mode, **after_cfg},
        }


def restore_gpu_intervention(adb, journal):
    """Mode-scoped rollback verifying package pin, external edits, and clean post-reset state."""
    with lock(journal):
        d = json.loads(journal.read_text(encoding='utf-8'))
        if (
            not isinstance(d, dict)
            or set(d) != {'schema', 'device', 'package', 'pin', 'original_mode', 'original_performance_override', 'target'}
            or d['schema'] != 'gpu-int-2'
            or d['device'] != adb.identity()
            or d['original_performance_override'] is not None
        ):
            raise RuntimeError('Invalid or mismatched GPU intervention journal')
        p = game_package(d['package'])
        orig = d['original_mode']
        target = d['target']
        if orig not in MODES or not isinstance(target, dict) or target.get('mode') != 'performance' or target.get('downscale') not in DOWNSCALES:
            raise ValueError('Invalid journal target or original mode')
        if pin_game_package(adb, p) != d['pin']:
            raise RuntimeError('Package identity changed; journal retained')
        st = game_status(adb, p)
        if st['current'] not in (orig, 'performance') or orig not in st['supported']:
            raise RuntimeError('External game mode change or original unavailable; journal retained')
        cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), p)
        if cfg['performance_fps'] is not None:
            raise RuntimeError('External FPS override detected; journal retained')
        if cfg['performance_downscale'] is not None and float(cfg['performance_downscale']) != float(target['downscale']):
            raise RuntimeError('External GPU downscale edit detected; journal retained')
        if adb.identity() != d['device'] or pin_game_package(adb, p) != d['pin']:
            raise RuntimeError('Device or package changed; journal retained')
        if cfg['performance_downscale'] is not None:
            adb.run('shell', 'cmd', 'game', 'reset', '--mode', 'performance', '--user', '0', p)
        if adb.identity() != d['device'] or pin_game_package(adb, p) != d['pin']:
            raise RuntimeError('Device or package changed after scoped reset; journal retained')
        if game_status(adb, p)['current'] != orig:
            adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', orig, p)
        final_mode = game_status(adb, p)['current']
        final_cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), p)
        if (
            adb.identity() != d['device']
            or pin_game_package(adb, p) != d['pin']
            or final_mode != orig
            or final_cfg['performance_downscale'] is not None
            or final_cfg['performance_fps'] is not None
        ):
            raise RuntimeError('GPU intervention restore verification failed; journal retained')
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
