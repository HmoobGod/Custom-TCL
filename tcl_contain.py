"""Hardened reversible package containment (NOT actual uninstallation) and firmware probe.

IMPORTANT:
- Disabling, suspending, or restricting background app-ops is NOT actual uninstallation;
  the package remains installed for user 0 (`installed=true`) and its factory APK stays
  on read-only partitions. Already-disabled apps (`enabled=3`) gain minimal plausible
  extra benefit from stacking additional restrictions.
- All parsers fail closed on missing, duplicate, UID-level, or ambiguous output.
- No `am force-stop` or dynamic `standby-bucket` writes (which are not exactly restorable).
- Device identity and exact expected state are revalidated before every transition, and
  restore refuses to overwrite external edits and verifies full final state before archiving.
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
VALID_APPOP_MODES = frozenset(('allow', 'ignore'))


def _parse_user0_flags(dump):
    user = re.findall(r'^[ \t]*User 0:[ \t]+([^ \t\r\n][^\r\n]*)', dump, re.M)
    if len(user) != 1:
        raise RuntimeError('Ambiguous primary user state')
    row = user[0]
    suspended = re.findall(r'\bsuspended=(true|false)\b', row)
    hidden = re.findall(r'\bhidden=(true|false)\b', row)
    if len(suspended) != 1 or len(hidden) != 1:
        raise RuntimeError('Missing or ambiguous User 0 suspended/hidden flags')
    return {
        'suspended': suspended[0] == 'true',
        'hidden': hidden[0] == 'true',
    }


def _parse_appop_mode(raw, op):
    """Require an explicit package-level allow/ignore mode; refuse UID overrides or ambiguous text."""
    text = (raw or '').strip()
    m = re.fullmatch(re.escape(op) + r':\s*(allow|ignore)(?:;[^\r\n]*)?', text)
    if not m:
        raise RuntimeError(f'Explicit package app-op mode unavailable for {op}')
    return m.group(1)


def _safe_shell(adb, *args):
    try:
        return adb.run('shell', *args)
    except Exception:
        return None


def inspect_state(adb, package, require_appops=True):
    pin, installed, enabled = inspect_factory(adb, package)
    dump = adb.run('shell', 'dumpsys', 'package', package)
    flags = _parse_user0_flags(dump)
    appops = {}
    for op in APPOPS:
        raw = adb.run('shell', 'cmd', 'appops', 'get', '--user', '0', package, op)
        try:
            appops[op] = _parse_appop_mode(raw, op)
        except RuntimeError:
            if require_appops:
                raise
    return {
        'pin': pin,
        'installed': installed,
        'enabled': enabled,
        'suspended': flags['suspended'],
        'hidden': flags['hidden'],
        'appops': appops,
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
    for p in targets:
        try:
            st = inspect_state(adb, p, require_appops=False)
            appops_ok = appops_ok or (len(st['appops']) == len(APPOPS))
            pkg_rows[p] = {
                'eligible': True,
                'installed': st['installed'],
                'enabled': st['enabled'],
                'suspended': st['suspended'],
                'hidden': st['hidden'],
                'appops': st['appops'],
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
                'confirmed_blocked_for_books_on_8188X_8REI_other_candidates_untested'
                if build_type == 'user'
                else 'unverified_non_user_build'
            ),
            'pm_disable_user': 'supported_not_actual_uninstall',
            'pm_suspend': 'listed_in_help_not_actual_uninstall' if pm_subcommands['suspend'] else 'unverified',
            'appops_background': 'explicit_mode_readable' if appops_ok else 'unverified_or_non_explicit',
            'pm_hide': 'restricted_for_shell_android_14',
            'shizuku_canta': 'unverified_run_tcl_fw_audit_gate_first',
            'device_owner_hide': 'not_actual_uninstall_requires_removing_all_accounts',
            'bootloader_root': 'unexecuted_carries_data_wipe_drm_and_ota_risks',
        },
        'packages': pkg_rows,
        'note': 'Read-only firmware capability probe; containment is NOT actual uninstallation.',
    }


def preview(adb, packages, advanced=False, use_suspend=False):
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
        st = inspect_state(adb, p, require_appops=True)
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
        ops_to_ignore = [op for op in APPOPS if st['appops'][op] != 'ignore']
        if not (needs_disable or needs_suspend or ops_to_ignore):
            continue
        rows[p] = {
            'pin': st['pin'],
            'original': {
                'enabled': st['enabled'],
                'suspended': st['suspended'],
                'appops': dict(st['appops']),
            },
            'planned': {
                'disable_user': needs_disable,
                'suspend': needs_suspend,
                'appops_ignore': ops_to_ignore,
            },
        }
    if adb.identity() != device:
        raise RuntimeError('Device changed')
    return {
        'device': device,
        'packages': rows,
        'note': (
            'Reversible package containment (NOT actual uninstallation; factory APK remains). '
            'Already-disabled apps gain minimal additional benefit from stacking restrictions.'
        ),
    }


def _validate_journal(adb, journal):
    d = json.loads(journal.read_text(encoding='utf-8'))
    if (
        not isinstance(d, dict)
        or set(d) != {'schema', 'device', 'packages'}
        or d['schema'] != 'contain-2'
        or d['device'] != adb.identity()
        or not isinstance(d['packages'], dict)
        or not d['packages']
    ):
        raise RuntimeError('Invalid containment journal/device')
    for p, row in d['packages'].items():
        select_packages([p], advanced=p in ADVANCED)
        if not isinstance(row, dict) or set(row) != {'pin', 'original', 'planned'}:
            raise RuntimeError('Invalid containment journal row')
        orig = row['original']
        planned = row['planned']
        if (
            not isinstance(orig, dict)
            or set(orig) != {'enabled', 'suspended', 'appops'}
            or type(orig['enabled']) is not int
            or orig['enabled'] not in (0, 1, 3)
            or type(orig['suspended']) is not bool
            or not isinstance(orig['appops'], dict)
            or set(orig['appops']) != set(APPOPS)
            or any(v not in VALID_APPOP_MODES for v in orig['appops'].values())
        ):
            raise RuntimeError('Invalid containment original state')
        if (
            not isinstance(planned, dict)
            or set(planned) != {'disable_user', 'suspend', 'appops_ignore'}
            or type(planned['disable_user']) is not bool
            or type(planned['suspend']) is not bool
            or not isinstance(planned['appops_ignore'], list)
            or any(op not in APPOPS for op in planned['appops_ignore'])
            or len(set(planned['appops_ignore'])) != len(planned['appops_ignore'])
        ):
            raise RuntimeError('Invalid containment planned actions')
    return d


def apply(adb, journal, packages, advanced=False, use_suspend=False):
    with lock(journal):
        if journal.exists():
            raise RuntimeError('Existing containment journal; restore first')
        info = preview(adb, packages, advanced, use_suspend=use_suspend)
        rows = info['packages']
        dev = info['device']
        if not rows:
            return {'changed': False, 'note': 'Selected packages already satisfy containment targets.'}
        save(journal, {'schema': 'contain-2', 'device': dev, 'packages': rows})
        # Revalidate complete preview (device AND packages) after journal creation.
        if preview(adb, packages, advanced, use_suspend=use_suspend) != info:
            raise RuntimeError('Preview changed; journal retained')
        applied = {}
        for p, row in rows.items():
            expected_enabled = row['original']['enabled']
            expected_suspended = row['original']['suspended']
            expected_appops = dict(row['original']['appops'])

            def _assert_expected():
                if adb.identity() != dev:
                    raise RuntimeError('Device changed; journal retained')
                st = inspect_state(adb, p, require_appops=True)
                if (
                    st['pin'] != row['pin']
                    or not st['installed']
                    or st['enabled'] != expected_enabled
                    or st['suspended'] != expected_suspended
                    or st['appops'] != expected_appops
                ):
                    raise RuntimeError('State changed; journal retained')

            summary = {'disable_user': False, 'suspend': False, 'appops': []}
            if row['planned']['disable_user']:
                _assert_expected()
                adb.run('shell', 'pm', 'disable-user', '--user', '0', p)
                expected_enabled = 3
                _assert_expected()
                summary['disable_user'] = True
            if row['planned']['suspend']:
                _assert_expected()
                adb.run('shell', 'pm', 'suspend', '--user', '0', p)
                expected_suspended = True
                _assert_expected()
                summary['suspend'] = True
            for op in row['planned']['appops_ignore']:
                _assert_expected()
                adb.run('shell', 'cmd', 'appops', 'set', '--user', '0', p, op, 'ignore')
                expected_appops[op] = 'ignore'
                _assert_expected()
                summary['appops'].append(op)
            applied[p] = summary
        return {
            'changed': True,
            'contained': applied,
            'note': 'Reversible containment applied (NOT actual uninstallation); journal recorded.',
        }


def restore(adb, journal):
    with lock(journal):
        d = _validate_journal(adb, journal)
        rows = d['packages']
        dev = d['device']
        # Validate all packages against recorded original/planned bounds before ANY write.
        for p, row in rows.items():
            st = inspect_state(adb, p, require_appops=True)
            orig = row['original']
            planned = row['planned']
            allowed_enabled = {orig['enabled']} | ({3} if planned['disable_user'] else set())
            allowed_suspended = {orig['suspended']} | ({True} if planned['suspend'] else set())
            if st['pin'] != row['pin'] or not st['installed']:
                raise RuntimeError('Package identity/state conflict; journal retained')
            if st['enabled'] not in allowed_enabled:
                raise RuntimeError('External enabled-state change; journal retained')
            if st['suspended'] not in allowed_suspended:
                raise RuntimeError('External suspend-state change; journal retained')
            for op in APPOPS:
                allowed_modes = {orig['appops'][op]} | ({'ignore'} if op in planned['appops_ignore'] else set())
                if st['appops'][op] not in allowed_modes:
                    raise RuntimeError(f'External app-op change ({op}); journal retained')
        for p, row in reversed(list(rows.items())):
            orig = row['original']
            planned = row['planned']
            for op in reversed(planned['appops_ignore']):
                if adb.identity() != dev:
                    raise RuntimeError('Device changed; journal retained')
                st = inspect_state(adb, p, require_appops=True)
                if st['appops'][op] != orig['appops'][op]:
                    if st['appops'][op] != 'ignore':
                        raise RuntimeError(f'External app-op change ({op}); journal retained')
                    adb.run('shell', 'cmd', 'appops', 'set', '--user', '0', p, op, orig['appops'][op])
                    if adb.identity() != dev or inspect_state(adb, p, require_appops=True)['appops'][op] != orig['appops'][op]:
                        raise RuntimeError(f'Appops {op} restore readback failed; journal retained')
            if planned['suspend']:
                if adb.identity() != dev:
                    raise RuntimeError('Device changed; journal retained')
                st = inspect_state(adb, p, require_appops=True)
                if st['suspended'] and not orig['suspended']:
                    adb.run('shell', 'pm', 'unsuspend', '--user', '0', p)
                    if adb.identity() != dev or inspect_state(adb, p, require_appops=True)['suspended'] != orig['suspended']:
                        raise RuntimeError('Unsuspend restore readback failed; journal retained')
            if planned['disable_user']:
                if adb.identity() != dev:
                    raise RuntimeError('Device changed; journal retained')
                st = inspect_state(adb, p, require_appops=True)
                if st['enabled'] != orig['enabled']:
                    if st['enabled'] != 3:
                        raise RuntimeError('External enabled-state change; journal retained')
                    cmd = {0: 'default-state', 1: 'enable', 3: 'disable-user'}[orig['enabled']]
                    adb.run('shell', 'pm', cmd, '--user', '0', p)
                    if adb.identity() != dev or inspect_state(adb, p, require_appops=True)['enabled'] != orig['enabled']:
                        raise RuntimeError('Enabled-state restore readback failed; journal retained')
        # Full final readback verification across all recorded packages before archiving.
        if adb.identity() != dev:
            raise RuntimeError('Device changed during final verification; journal retained')
        for p, row in rows.items():
            st = inspect_state(adb, p, require_appops=True)
            orig = row['original']
            if (
                st['pin'] != row['pin']
                or not st['installed']
                or st['enabled'] != orig['enabled']
                or st['suspended'] != orig['suspended']
                or st['appops'] != orig['appops']
            ):
                raise RuntimeError('Final containment restore verification failed; journal retained')
        return {'restored': True, 'archive': archive(journal)}


def operation(adb, folder, action, packages=(), advanced=False, use_suspend=False):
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
    p.add_argument('--include-suspend', action='store_true')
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
        result = preview(adb, packages, a.validated_disable_trial, use_suspend=a.include_suspend)
    else:
        result = operation(
            adb,
            Path.home() / '.custom-tcl',
            a.action,
            packages,
            a.validated_disable_trial,
            use_suspend=a.include_suspend,
        )
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
