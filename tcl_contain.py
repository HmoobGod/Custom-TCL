"""Reversible multi-layer system-app containment and read-only firmware capability probe.

Designed for TCL 8188X / Android 14 (8REI) where retail `user` firmware blocks
`pm uninstall --user 0` with `User version can not delete system package`.
All containment actions use supported Android 14 shell APIs, record exact
original state to an fsynced recovery journal before any write, verify readback,
and restore cleanly without root, bootloader unlock, account removal, or data wipe.
"""
import argparse
import json
import re
from pathlib import Path
from tcl_ui import ADB, lock, save
from tcl_oem import preview as oem_preview
from tcl_optimize import archive
from tcl_remove import (
    ADVANCED,
    ALLOWED,
    RECOMMENDED,
    inspect as inspect_factory,
    select as select_packages,
)

CONFLICTS = ('quick', 'packages', 'oem', 'nps', 'remove')
APPOPS = ('RUN_IN_BACKGROUND', 'RUN_ANY_IN_BACKGROUND')
VALID_APPOP_MODES = frozenset(('allow', 'ignore', 'deny', 'default', 'foreground'))
BUCKET_CODES = {
    '5': 'exempted',
    '10': 'active',
    '20': 'working_set',
    '30': 'frequent',
    '40': 'rare',
    '45': 'restricted',
    '50': 'never',
}
VALID_BUCKETS = frozenset(BUCKET_CODES.values())
RESTRICTIBLE_BUCKETS = frozenset(('active', 'working_set', 'frequent', 'rare'))


def _parse_user0_flags(dump):
    user = re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)', dump, re.M)
    if len(user) != 1:
        raise RuntimeError('Ambiguous primary user state')
    row = user[0]
    suspended = re.findall(r'\bsuspended=(true|false)\b', row)
    hidden = re.findall(r'\bhidden=(true|false)\b', row)
    stopped = re.findall(r'\bstopped=(true|false)\b', row)
    return {
        'suspended': suspended[0] == 'true' if len(suspended) == 1 else False,
        'hidden': hidden[0] == 'true' if len(hidden) == 1 else False,
        'stopped': stopped[0] == 'true' if len(stopped) == 1 else False,
    }


def _parse_appop_mode(raw, op):
    text = (raw or '').strip()
    if not text:
        return None
    if re.search(r'No operations\.?', text, re.I):
        return 'default'
    m = re.search(r'\b' + re.escape(op) + r':\s*([a-zA-Z_]+)', text)
    if m and m.group(1).lower() in VALID_APPOP_MODES:
        return m.group(1).lower()
    return None


def _parse_standby_bucket(raw):
    text = (raw or '').strip().lower()
    if not text:
        return None
    if text in BUCKET_CODES:
        return BUCKET_CODES[text]
    if text in VALID_BUCKETS:
        return text
    m = re.search(r'\b(5|10|20|30|40|45|50|exempted|active|working_set|frequent|rare|restricted|never)\b', text)
    if m:
        token = m.group(1)
        return BUCKET_CODES.get(token, token)
    return None


def _safe_shell(adb, *args):
    try:
        return adb.run('shell', *args)
    except Exception:
        return None


def inspect_state(adb, package):
    pin, installed, enabled = inspect_factory(adb, package)
    dump = adb.run('shell', 'dumpsys', 'package', package)
    flags = _parse_user0_flags(dump)
    appops = {}
    for op in APPOPS:
        raw = _safe_shell(adb, 'cmd', 'appops', 'get', '--user', '0', package, op)
        mode = _parse_appop_mode(raw, op)
        if mode is not None:
            appops[op] = mode
    bucket_raw = _safe_shell(adb, 'am', 'get-standby-bucket', '--user', '0', package)
    bucket = _parse_standby_bucket(bucket_raw)
    return {
        'pin': pin,
        'installed': installed,
        'enabled': enabled,
        'suspended': flags['suspended'],
        'hidden': flags['hidden'],
        'stopped': flags['stopped'],
        'appops': appops,
        'standby_bucket': bucket,
    }


def probe_firmware(adb, packages=None):
    device = adb.identity()
    targets = tuple(packages) if packages else RECOMMENDED
    for p in targets:
        if p not in ALLOWED:
            raise ValueError('Package outside reviewed list')
    build_type = (_safe_shell(adb, 'getprop', 'ro.build.type') or 'unknown').strip()
    pm_help = _safe_shell(adb, 'cmd', 'package', 'help') or _safe_shell(adb, 'pm') or ''
    pm_lower = pm_help.lower()
    pm_subcommands = {
        'uninstall': 'uninstall' in pm_lower,
        'disable_user': 'disable-user' in pm_lower,
        'suspend': 'suspend' in pm_lower,
        'unsuspend': 'unsuspend' in pm_lower,
        'hide': 'hide' in pm_lower,
        'uninstall_system_updates': 'uninstall-system-updates' in pm_lower,
    }
    pkg_rows = {}
    appops_ok = False
    bucket_ok = False
    for p in targets:
        try:
            st = inspect_state(adb, p)
            appops_ok = appops_ok or bool(st['appops'])
            bucket_ok = bucket_ok or (st['standby_bucket'] is not None)
            pkg_rows[p] = {
                'eligible': True,
                'installed': st['installed'],
                'enabled': st['enabled'],
                'suspended': st['suspended'],
                'hidden': st['hidden'],
                'stopped': st['stopped'],
                'appops': st['appops'],
                'standby_bucket': st['standby_bucket'],
                'codePath': st['pin']['path'],
                'version': st['pin']['version'],
            }
        except Exception as exc:
            pkg_rows[p] = {'eligible': False, 'reason': str(exc)}
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'build_type': build_type,
        'pm_subcommands': pm_subcommands,
        'pathways': {
            'pm_uninstall_user0': (
                'blocked_on_tcl_user_build'
                if build_type == 'user'
                else 'unverified_non_user_build'
            ),
            'pm_disable_user': 'supported_confirmed',
            'pm_suspend': 'supported_in_help' if pm_subcommands['suspend'] else 'unverified',
            'appops_background': 'supported' if appops_ok else 'unverified',
            'standby_bucket': 'supported' if bucket_ok else 'unverified',
            'pm_hide': 'restricted_for_shell_android_14',
            'shizuku_canta': 'unverified_same_uid_2000_binder_api',
            'device_owner_hide': 'available_but_requires_removing_all_accounts',
            'bootloader_root': 'unexecuted_breaks_widevine_l1_ota_and_wipes_data',
        },
        'packages': pkg_rows,
        'note': 'Read-only firmware capability probe; zero device mutations performed.',
    }


def preview(adb, packages, advanced=False, use_suspend=True):
    select_packages(packages, advanced)
    device = adb.identity()
    if (
        adb.run('shell', 'settings', 'get', 'global', 'device_provisioned') != '1'
        or adb.run('shell', 'settings', 'get', 'secure', 'user_setup_complete') != '1'
    ):
        raise RuntimeError('Setup incomplete')
    policy = adb.run('shell', 'dumpsys', 'device_policy')
    if not re.search(r'Device Policy Manager|DevicePolicyManager', policy, re.I) or re.search(
        r'permission denial|permission denied|error:', policy, re.I
    ):
        raise RuntimeError('Device policy unknown')
    rows = {}
    for p in packages:
        st = inspect_state(adb, p)
        if not st['installed']:
            continue
        if p in policy:
            raise RuntimeError('Package involved in device policy')
        if p in ADVANCED:
            info = oem_preview(adb, p)
            if info['pin'] != st['pin'] or info['original'] != st['enabled'] or info['device'] != device:
                raise RuntimeError('OEM identity mismatch')
        needs_disable = st['enabled'] != 3
        needs_suspend = bool(use_suspend and not st['suspended'])
        needs_appops = any(st['appops'].get(op) != 'ignore' for op in st['appops'])
        needs_bucket = st['standby_bucket'] in RESTRICTIBLE_BUCKETS
        if not (needs_disable or needs_suspend or needs_appops or needs_bucket):
            continue
        rows[p] = {
            'pin': st['pin'],
            'original': {
                'enabled': st['enabled'],
                'suspended': st['suspended'],
                'appops': dict(st['appops']),
                'standby_bucket': st['standby_bucket'],
            },
            'planned': {
                'disable_user': needs_disable,
                'suspend': needs_suspend,
                'appops_ignore': [op for op in APPOPS if op in st['appops'] and st['appops'][op] != 'ignore'],
                'standby_restricted': needs_bucket,
                'force_stop': True,
            },
        }
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'packages': rows,
        'note': (
            'Reversible multi-layer containment (disable-user, optional suspend, '
            'background appops ignore, restricted standby bucket, force-stop). '
            'Factory APK and user data are preserved.'
        ),
    }


def _validate_journal(adb, journal):
    d = json.loads(journal.read_text(encoding='utf-8'))
    if (
        not isinstance(d, dict)
        or set(d) != {'schema', 'device', 'packages'}
        or d['schema'] != 'contain-1'
        or d['device'] != adb.identity()
        or not isinstance(d['packages'], dict)
        or not d['packages']
    ):
        raise RuntimeError('Invalid containment journal/device')
    for p, row in d['packages'].items():
        select_packages([p], advanced=p in ADVANCED)
        if not isinstance(row, dict) or set(row) != {'pin', 'original'}:
            raise RuntimeError('Invalid containment journal row')
        orig = row['original']
        if (
            not isinstance(orig, dict)
            or set(orig) != {'enabled', 'suspended', 'appops', 'standby_bucket'}
            or type(orig['enabled']) is not int
            or orig['enabled'] not in (0, 1, 3)
            or type(orig['suspended']) is not bool
            or not isinstance(orig['appops'], dict)
            or any(k not in APPOPS or v not in VALID_APPOP_MODES for k, v in orig['appops'].items())
            or (orig['standby_bucket'] is not None and orig['standby_bucket'] not in VALID_BUCKETS)
        ):
            raise RuntimeError('Invalid containment original state')
    return d


def apply(adb, journal, packages, advanced=False, use_suspend=True):
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing containment journal; restore first')
        info = preview(adb, packages, advanced, use_suspend=use_suspend)
        rows = info['packages']
        dev = info['device']
        if not rows:
            return {'changed': False, 'note': 'All selected packages are already fully contained.'}
        journal_payload = {
            'schema': 'contain-1',
            'device': dev,
            'packages': {p: {'pin': row['pin'], 'original': row['original']} for p, row in rows.items()},
        }
        save(journal, journal_payload)
        if preview(adb, packages, advanced, use_suspend=use_suspend)['packages'] != rows:
            raise RuntimeError('Preview changed; journal retained')
        applied = {}
        for p, row in rows.items():
            if adb.identity() != dev:
                raise RuntimeError('Device changed; journal retained')
            st = inspect_state(adb, p)
            if st['pin'] != row['pin'] or not st['installed']:
                raise RuntimeError('Package identity/state changed; journal retained')
            summary = {'disable_user': False, 'suspend': False, 'suspend_note': None, 'appops': [], 'standby_bucket': False}
            if row['planned']['disable_user']:
                adb.run('shell', 'pm', 'disable-user', '--user', '0', p)
                if inspect_state(adb, p)['enabled'] != 3:
                    raise RuntimeError('Disable readback failed; journal retained')
                summary['disable_user'] = True
            if row['planned']['suspend']:
                try:
                    adb.run('shell', 'pm', 'suspend', '--user', '0', p)
                    if inspect_state(adb, p)['suspended']:
                        summary['suspend'] = True
                    else:
                        summary['suspend_note'] = 'pm suspend returned without suspended=true; continuing with remaining layers'
                except Exception as exc:
                    summary['suspend_note'] = f'pm suspend unavailable on firmware ({exc}); continuing with remaining layers'
            for op in row['planned']['appops_ignore']:
                adb.run('shell', 'cmd', 'appops', 'set', '--user', '0', p, op, 'ignore')
                if inspect_state(adb, p)['appops'].get(op) != 'ignore':
                    raise RuntimeError(f'Appops {op} readback failed; journal retained')
                summary['appops'].append(op)
            if row['planned']['standby_restricted']:
                adb.run('shell', 'am', 'set-standby-bucket', '--user', '0', p, 'restricted')
                if inspect_state(adb, p)['standby_bucket'] != 'restricted':
                    raise RuntimeError('Standby bucket readback failed; journal retained')
                summary['standby_bucket'] = True
            _safe_shell(adb, 'am', 'force-stop', '--user', '0', p)
            applied[p] = summary
        return {
            'changed': True,
            'contained': applied,
            'note': 'Reversible containment applied; journal recorded for full restoration.',
        }


def restore(adb, journal):
    with lock(journal):
        d = _validate_journal(adb, journal)
        rows = d['packages']
        dev = d['device']
        for p, row in rows.items():
            st = inspect_state(adb, p)
            if st['pin'] != row['pin'] or not st['installed']:
                raise RuntimeError('Package identity/state conflict; journal retained')
            if st['enabled'] not in (row['original']['enabled'], 3):
                raise RuntimeError('External enabled-state change; journal retained')
        for p, row in reversed(list(rows.items())):
            if adb.identity() != dev:
                raise RuntimeError('Device changed; journal retained')
            orig = row['original']
            st = inspect_state(adb, p)
            if orig['standby_bucket'] in RESTRICTIBLE_BUCKETS and st['standby_bucket'] != orig['standby_bucket']:
                adb.run('shell', 'am', 'set-standby-bucket', '--user', '0', p, orig['standby_bucket'])
                if inspect_state(adb, p)['standby_bucket'] != orig['standby_bucket']:
                    raise RuntimeError('Standby bucket restore readback failed; journal retained')
            for op, mode in orig['appops'].items():
                if st['appops'].get(op) != mode:
                    adb.run('shell', 'cmd', 'appops', 'set', '--user', '0', p, op, mode)
                    if inspect_state(adb, p)['appops'].get(op) != mode:
                        raise RuntimeError(f'Appops {op} restore readback failed; journal retained')
            if st['suspended'] and not orig['suspended']:
                adb.run('shell', 'pm', 'unsuspend', '--user', '0', p)
                if inspect_state(adb, p)['suspended']:
                    raise RuntimeError('Unsuspend restore readback failed; journal retained')
            if st['enabled'] != orig['enabled']:
                cmd = {0: 'default-state', 1: 'enable', 3: 'disable-user'}[orig['enabled']]
                adb.run('shell', 'pm', cmd, '--user', '0', p)
                if inspect_state(adb, p)['enabled'] != orig['enabled']:
                    raise RuntimeError('Enabled-state restore readback failed; journal retained')
        return {'restored': True, 'archive': archive(journal)}


def operation(adb, folder, action, packages=(), advanced=False, use_suspend=True):
    if action not in ('contain', 'restore'):
        raise ValueError('Unknown containment operation')
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    j = folder / 'TCL-contain-restore.json'
    with lock(folder / 'TCL-gui-operation.json'):
        if any((folder / ('TCL-' + k + '-restore.json')).exists() for k in CONFLICTS):
            raise RuntimeError('Resolve overlapping optimizer journals first')
        return restore(adb, j) if action == 'restore' else apply(adb, j, packages, advanced, use_suspend=use_suspend)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('probe', 'preview', 'contain', 'restore'))
    p.add_argument('--adb', default='adb.exe')
    p.add_argument('--packages', nargs='+')
    p.add_argument('--recommended', action='store_true')
    p.add_argument('--validated-disable-trial', action='store_true')
    p.add_argument('--no-suspend', action='store_true')
    p.add_argument('--confirm', action='store_true')
    a = p.parse_args()
    if a.action in ('contain', 'restore') and not a.confirm:
        p.error('Explicit confirmation required')
    if a.recommended and a.packages:
        p.error('Choose one selection')
    adb = ADB(a.adb)
    packages = RECOMMENDED if a.recommended else a.packages or ()
    if a.action == 'probe':
        result = probe_firmware(adb, packages or None)
    elif a.action == 'preview':
        result = preview(adb, packages, a.validated_disable_trial, use_suspend=not a.no_suspend)
    else:
        result = operation(
            adb,
            Path.home() / '.custom-tcl',
            a.action,
            packages,
            a.validated_disable_trial,
            use_suspend=not a.no_suspend,
        )
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
