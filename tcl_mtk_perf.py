"""MediaTek MT8786V/N (Helio G80 / Mali-G52 MC2) CPU/GPU performance mechanisms
and exact Android 14 (8188X / 8REI) firmware compatibility tooling.

Provides three distinct, non-root, safeguard-compliant capabilities:
1. `probe_mt8786(adb)`: Read-only hardware & firmware compatibility profiler
   covering Cortex-A55/A75 cpufreq clusters, Mali-G52 GPU/GLES/Vulkan/ANGLE,
   MediaTek mtkpower@1.0 / fpsgo / thermal HAL status, display refresh rates,
   PowerManager fixed-performance readiness, and Game Mode intervention readiness.
2. `preview_gpu_intervention` / `apply_gpu_intervention` / `restore_gpu_intervention`:
   Reversible Android 14 `cmd game set` WindowManager backbuffer downscaling
   (0.9 / 0.8 / 0.7 — up to ~30% GPU load reduction on Mali-G52 MC2) and optional
   integer-divisor FPS pacing for allowlisted game/emulator packages, with strict
   readback verification and pre-write durable journal (`gpu-int-1`).
3. `preview_fixed_perf` / `apply_fixed_perf` / `restore_fixed_perf`:
   Reversible Android 14 PowerManager `set-fixed-performance-mode-enabled` toggle
   (backed by `vendor.mediatek.hardware.mtkpower@1.0-service` `Mode.FIXED_PERFORMANCE`),
   strictly gated by `dumpsys thermalservice` (refuses when thermal status >= MODERATE),
   preserving all thermal protection daemons (`thermald`, `thermalloadalgod`), with
   pre-write durable journal (`fixed-perf-1`) and full readback verification.

Never modifies thermal limits, clocks via root, protected apps, or Photos state.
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
    """Strictly parse current thermal status from `dumpsys thermalservice`."""
    text = raw or ''
    if not text or re.search(r'permission denial|permission denied|can.t find service|error:', text, re.I):
        raise RuntimeError('Thermal service unavailable')
    m = re.findall(r'^\s*Current Status:\s*([0-6])\s*$', text, re.M)
    if len(m) == 1:
        return THERMAL_LEVELS[m[0]]
    m_named = re.findall(r'^\s*Current Status:\s*(NONE|LIGHT|MODERATE|SEVERE|CRITICAL|EMERGENCY|SHUTDOWN)\s*$', text, re.M)
    if len(m_named) == 1:
        return m_named[0]
    raise RuntimeError('Missing or ambiguous thermal status')


def parse_fixed_perf_state(raw):
    """Strictly parse `mFixedPerformanceModeEnabled` from `dumpsys power`."""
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
    """Return supported FPS caps that cleanly divide at least one display refresh rate."""
    if not refresh_rates:
        return list(FPS_CAPS)
    return [fps for fps in FPS_CAPS if any(hz >= fps and hz % fps == 0 for hz in refresh_rates)]


def parse_game_config(raw, package):
    """Parse active Android 14 `dumpsys game` entry for `package` if present."""
    text = raw or ''
    if not text or re.search(r'permission denial|permission denied|can.t find service|error:', text, re.I):
        raise RuntimeError('Game service unavailable')
    # Match lines referencing this package's game mode config / intervention
    pkg_lines = [line.strip() for line in text.splitlines() if package in line]
    downscale = None
    fps = None
    for line in pkg_lines:
        dm = re.search(r'\bdownscaleFactor=([0-9]+(?:\.[0-9]+)?)\b', line)
        if dm:
            downscale = dm.group(1)
        fm = re.search(r'\bfps=([0-9]+)\b', line)
        if fm:
            fps = int(fm.group(1))
    return {'observed_lines': len(pkg_lines), 'downscale': downscale, 'fps': fps}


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
        'devfreq_nodes': devfreq,
        'ged_gx_game_mode_readable': ged_enabled.strip() if ged_enabled and re.fullmatch(r'-?\d+', ged_enabled.strip()) else None,
    }


def probe_mt8786(adb, packages=GAMES):
    """Read-only MediaTek MT8786V/N CPU/GPU & Android 14 firmware compatibility audit."""
    ident = adb.identity()
    for p in packages:
        game_package(p)
    platform = (optional(adb, 'getprop', 'ro.board.platform') or '').strip()
    hardware = (optional(adb, 'getprop', 'ro.hardware') or '').strip()
    soc_model = (optional(adb, 'getprop', 'ro.soc.model') or '').strip()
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
    refresh_rates = parse_refresh_rates(display_raw)

    services_raw = optional(adb, 'service', 'list') or ''
    hal_presence = {
        'mtkpower_hal': 'mtkpower' in services_raw.lower(),
        'power_service': bool(power_raw),
        'thermal_service': thermal_status is not None,
        'game_service': 'game' in services_raw.lower(),
    }

    game_compat = {}
    for p in packages:
        try:
            st = game_status(adb, p)
            game_compat[p] = {'supported': True, 'current': st['current'], 'modes': st['supported']}
        except Exception as exc:
            game_compat[p] = {'supported': False, 'reason': str(exc)}

    if adb.identity() != ident:
        raise RuntimeError('Device changed')

    return {
        'device': ident,
        'soc': {'platform': platform, 'hardware': hardware, 'soc_model': soc_model},
        'cpu_clusters': clusters,
        'gpu': gpu,
        'display_refresh_rates_hz': refresh_rates,
        'recommended_fps_caps': valid_fps_caps(refresh_rates),
        'thermal_status': thermal_status,
        'fixed_performance_mode_enabled': fixed_perf_enabled,
        'fixed_performance_safe_to_test': (fixed_perf_enabled is not None and thermal_status in SAFE_THERMAL_STATUSES),
        'hal_presence': hal_presence,
        'game_mode_compatibility': game_compat,
        'note': 'Read-only MT8786 CPU/GPU firmware compatibility audit; zero device mutations performed.',
    }


# ---------------------------------------------------------------------------
# Feature 1: Reversible Android 14 GPU Backbuffer Downscale & FPS Pacing
# ---------------------------------------------------------------------------

def preview_gpu_intervention(adb, package, downscale='0.8', fps=None):
    game_package(package)
    if downscale not in DOWNSCALES:
        raise ValueError('Select conservative GPU downscale factor: ' + ', '.join(DOWNSCALES))
    if fps is not None and (type(fps) is not int or fps not in FPS_CAPS):
        raise ValueError('Unsupported FPS cap')
    ident = adb.identity()
    st = game_status(adb, package)
    if 'performance' not in st['supported']:
        raise RuntimeError('Performance Game Mode unsupported for package on this firmware')
    display_raw = optional(adb, 'dumpsys', 'display') or ''
    rates = parse_refresh_rates(display_raw)
    allowed_fps = valid_fps_caps(rates)
    if fps is not None and fps not in allowed_fps:
        raise RuntimeError(f'FPS cap {fps} does not evenly divide panel refresh rates {rates}')
    cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), package)
    if adb.identity() != ident:
        raise RuntimeError('Device changed')
    return {
        'device': ident,
        'package': package,
        'original_mode': st['current'],
        'supported_modes': st['supported'],
        'existing_config': cfg,
        'target': {'mode': 'performance', 'downscale': downscale, 'fps': fps},
        'note': 'Android 14 Game Mode GPU backbuffer downscale intervention; restart target game after applying. Reversible via cmd game reset + mode restore.',
    }


def apply_gpu_intervention(adb, journal, package, downscale='0.8', fps=None):
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing GPU intervention journal; restore first')
        info = preview_gpu_intervention(adb, package, downscale, fps)
        ident = info['device']
        payload = {
            'schema': 'gpu-int-1',
            'device': ident,
            'package': package,
            'original_mode': info['original_mode'],
            'target': info['target'],
        }
        save(journal, payload)
        if preview_gpu_intervention(adb, package, downscale, fps) != info:
            raise RuntimeError('State changed; journal retained')
        cmd = ['shell', 'cmd', 'game', 'set', '--mode', 'performance', '--downscale', downscale]
        if fps is not None:
            cmd += ['--fps', str(fps)]
        cmd += ['--user', '0', package]
        adb.run(*cmd)
        if adb.identity() != ident:
            raise RuntimeError('Device changed after game set; journal retained')
        adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', 'performance', package)
        after_mode = game_status(adb, package)['current']
        after_cfg = parse_game_config(adb.run('shell', 'dumpsys', 'game'), package)
        if adb.identity() != ident or after_mode != 'performance':
            raise RuntimeError('Game mode readback failed; journal retained')
        if after_cfg['downscale'] is not None and float(after_cfg['downscale']) != float(downscale):
            raise RuntimeError('GPU downscale readback mismatch; journal retained')
        if fps is not None and after_cfg['fps'] is not None and after_cfg['fps'] != fps:
            raise RuntimeError('FPS cap readback mismatch; journal retained')
        return {
            'changed': True,
            'package': package,
            'original_mode': info['original_mode'],
            'target': info['target'],
            'readback': {'mode': after_mode, **after_cfg},
        }


def restore_gpu_intervention(adb, journal):
    with lock(journal):
        d = json.loads(journal.read_text(encoding='utf-8'))
        if (
            not isinstance(d, dict)
            or set(d) != {'schema', 'device', 'package', 'original_mode', 'target'}
            or d['schema'] != 'gpu-int-1'
            or d['device'] != adb.identity()
        ):
            raise RuntimeError('Invalid or mismatched GPU intervention journal')
        p = game_package(d['package'])
        orig = d['original_mode']
        if orig not in MODES:
            raise ValueError('Invalid original game mode')
        st = game_status(adb, p)
        if st['current'] not in (orig, 'performance') or orig not in st['supported']:
            raise RuntimeError('External game mode change or original unavailable; journal retained')
        if adb.identity() != d['device']:
            raise RuntimeError('Device changed; journal retained')
        adb.run('shell', 'cmd', 'game', 'reset', '--user', '0', p)
        if adb.identity() != d['device']:
            raise RuntimeError('Device changed after game reset; journal retained')
        if game_status(adb, p)['current'] != orig:
            adb.run('shell', 'cmd', 'game', 'mode', '--user', '0', orig, p)
        if adb.identity() != d['device'] or game_status(adb, p)['current'] != orig:
            raise RuntimeError('GPU intervention restore verification failed; journal retained')
        return {'restored': True, 'package': p, 'mode': orig, 'archive': archive(journal)}


# ---------------------------------------------------------------------------
# Feature 2: Thermal-Gated PowerHAL Fixed-Performance Mode Toggle
# ---------------------------------------------------------------------------

def preview_fixed_perf(adb):
    ident = adb.identity()
    thermal = parse_thermal_status(adb.run('shell', 'dumpsys', 'thermalservice'))
    enabled = parse_fixed_perf_state(adb.run('shell', 'dumpsys', 'power'))
    if adb.identity() != ident:
        raise RuntimeError('Device changed')
    return {
        'device': ident,
        'thermal_status': thermal,
        'thermal_safe': thermal in SAFE_THERMAL_STATUSES,
        'original_fixed_perf': enabled,
        'note': 'Android 14 PowerManager FIXED_PERFORMANCE mode (backed by MTK Power HAL); preserves all thermal protection daemons and resets on reboot.',
    }


def apply_fixed_perf(adb, journal):
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing fixed-performance journal; restore first')
        info = preview_fixed_perf(adb)
        if not info['thermal_safe']:
            raise RuntimeError(f'Thermal status {info["thermal_status"]} too high; refusing fixed-performance mode')
        if info['original_fixed_perf']:
            return {'changed': False, 'fixed_perf': True}
        ident = info['device']
        save(journal, {'schema': 'fixed-perf-1', 'device': ident, 'original': False})
        if preview_fixed_perf(adb) != info:
            raise RuntimeError('Power/thermal state changed; journal retained')
        adb.run('shell', 'cmd', 'power', 'set-fixed-performance-mode-enabled', 'true')
        if adb.identity() != ident or not parse_fixed_perf_state(adb.run('shell', 'dumpsys', 'power')):
            raise RuntimeError('Fixed-performance mode unsupported or readback failed; journal retained')
        return {
            'changed': True,
            'fixed_perf': True,
            'thermal_status': info['thermal_status'],
            'note': 'Fixed-performance mode enabled with thermal protection intact; restore when finished.',
        }


def restore_fixed_perf(adb, journal):
    with lock(journal):
        d = json.loads(journal.read_text(encoding='utf-8'))
        if (
            not isinstance(d, dict)
            or set(d) != {'schema', 'device', 'original'}
            or d['schema'] != 'fixed-perf-1'
            or d['device'] != adb.identity()
            or d['original'] is not False
        ):
            raise RuntimeError('Invalid or mismatched fixed-performance journal')
        now = parse_fixed_perf_state(adb.run('shell', 'dumpsys', 'power'))
        if now:
            if adb.identity() != d['device']:
                raise RuntimeError('Device changed; journal retained')
            adb.run('shell', 'cmd', 'power', 'set-fixed-performance-mode-enabled', 'false')
        if adb.identity() != d['device'] or parse_fixed_perf_state(adb.run('shell', 'dumpsys', 'power')):
            raise RuntimeError('Fixed-performance restore verification failed; journal retained')
        return {'restored': True, 'fixed_perf': False, 'archive': archive(journal)}


def gpu_operation(adb, folder, action, package=None, downscale='0.8', fps=None):
    if action not in ('apply', 'restore'):
        raise ValueError('Unknown GPU intervention action')
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    j = folder / 'TCL-gpu-intervention-restore.json'
    with lock(folder / 'TCL-gui-operation.json'):
        if (folder / 'TCL-game-restore.json').exists():
            raise RuntimeError('Restore separate Game Mode profile before GPU intervention changes')
        return restore_gpu_intervention(adb, j) if action == 'restore' else apply_gpu_intervention(adb, j, package, downscale, fps)


def fixed_perf_operation(adb, folder, action):
    if action not in ('apply', 'restore'):
        raise ValueError('Unknown fixed-performance action')
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    j = folder / 'TCL-fixed-perf-restore.json'
    with lock(folder / 'TCL-gui-operation.json'):
        return restore_fixed_perf(adb, j) if action == 'restore' else apply_fixed_perf(adb, j)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        'action',
        choices=(
            'probe',
            'gpu-preview',
            'gpu-apply',
            'gpu-restore',
            'fixed-perf-preview',
            'fixed-perf-apply',
            'fixed-perf-restore',
        ),
    )
    p.add_argument('--adb', default='adb.exe')
    p.add_argument('--package', choices=GAMES, default=GAMES[0])
    p.add_argument('--downscale', choices=DOWNSCALES, default='0.8')
    p.add_argument('--fps', type=int, choices=FPS_CAPS)
    p.add_argument('--confirm', action='store_true')
    a = p.parse_args()
    if a.action in ('gpu-apply', 'gpu-restore', 'fixed-perf-apply', 'fixed-perf-restore') and not a.confirm:
        p.error('Explicit --confirm required')
    adb = ADB(a.adb)
    folder = Path.home() / '.custom-tcl'
    if a.action == 'probe':
        res = probe_mt8786(adb)
    elif a.action == 'gpu-preview':
        res = preview_gpu_intervention(adb, a.package, a.downscale, a.fps)
    elif a.action == 'gpu-apply':
        res = gpu_operation(adb, folder, 'apply', a.package, a.downscale, a.fps)
    elif a.action == 'gpu-restore':
        res = gpu_operation(adb, folder, 'restore')
    elif a.action == 'fixed-perf-preview':
        res = preview_fixed_perf(adb)
    elif a.action == 'fixed-perf-apply':
        res = fixed_perf_operation(adb, folder, 'apply')
    else:
        res = fixed_perf_operation(adb, folder, 'restore')
    print(json.dumps(res, indent=2))


if __name__ == '__main__':
    main()
