import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tcl_contain as c
import tcl_remove as r
from tcl_ui import ADB, ADBCommandError

P, Q = r.RECOMMENDED[:2]


class ContainmentFake:
    def __init__(self):
        self.rows = {
            P: {'installed': True, 'enabled': 3, 'suspended': False, 'appops': {'RUN_IN_BACKGROUND': 'allow', 'RUN_ANY_IN_BACKGROUND': 'allow'}, 'bucket': 'active'},
            Q: {'installed': True, 'enabled': 0, 'suspended': False, 'appops': {'RUN_IN_BACKGROUND': 'default', 'RUN_ANY_IN_BACKGROUND': 'allow'}, 'bucket': 'working_set'},
        }
        self.serial = 'fixture'
        self.writes = []
        self.version = '142891'
        self.flags = 'SYSTEM HAS_CODE'
        self.private = 'PRODUCT'
        self.path = '/product/app/Books'
        self.shared = False
        self.policy = 'Current Device Policy Manager state:'
        self.build_type = 'user'
        self.suspend_fail = False
        self.fail_on = None
        self.j = None

    def identity(self):
        return {'serial': self.serial, 'firmware': 'TCL/8188X2_CA/Venus_WF_NA_OM:14/UP1A.231005.007/8REI:user/release-keys', 'model': '8188X'}

    def run(self, *a):
        if a[1:3] == ('getprop', 'ro.build.type'):
            return self.build_type
        if a[1:4] == ('cmd', 'package', 'help'):
            return 'Package manager (package) commands:\n  uninstall\n  disable-user\n  suspend\n  unsuspend\n  hide\n  uninstall-system-updates\n'
        if a[1:4] == ('pm', 'list', 'packages'):
            return '\n'.join(f'package:{p} uid:{10001 if self.shared else 10001 + i}' for i, p in enumerate(self.rows))
        if a[1:3] == ('dumpsys', 'package'):
            p = a[-1]
            row = self.rows[p]
            return (
                f'Package [{p}] (x):\n'
                f'  pkgFlags=[ {self.flags} ]\n'
                f'  privatePkgFlags=[ {self.private} ]\n'
                f'  versionCode={self.version} minSdk=24 targetSdk=35\n'
                f'  codePath={self.path}\n'
                f'  User 0: ceDataInode=4023 installed={str(row["installed"]).lower()} hidden=false '
                f'suspended={str(row["suspended"]).lower()} stopped=false enabled={row["enabled"]}\n'
                f'  User 0:\n'
            )
        if a[1] == 'settings':
            return '1'
        if a[1:3] == ('dumpsys', 'device_policy'):
            return self.policy
        if a[1:5] == ('cmd', 'appops', 'get', '--user'):
            p, op = a[6], a[7]
            mode = self.rows[p]['appops'][op]
            return 'No operations.' if mode == 'default' else f'{op}: {mode}; time=+1m ago'
        if a[1:4] == ('am', 'get-standby-bucket', '--user'):
            p = a[5]
            code = {'exempted': '5', 'active': '10', 'working_set': '20', 'frequent': '30', 'rare': '40', 'restricted': '45', 'never': '50'}[self.rows[p]['bucket']]
            return code
        if a[1:3] in (('pm', 'disable-user'), ('pm', 'enable'), ('pm', 'default-state')):
            assert self.j.exists()
            self.writes.append(a)
            p = a[-1]
            self.rows[p]['enabled'] = {'disable-user': 3, 'enable': 1, 'default-state': 0}[a[2]]
            if self.fail_on == ('pm', a[2], p):
                raise RuntimeError('injected failure')
            return ''
        if a[1:3] == ('pm', 'suspend'):
            assert self.j.exists()
            self.writes.append(a)
            if self.suspend_fail:
                raise ADBCommandError(a, 1, 'Failure: suspend blocked')
            self.rows[a[-1]]['suspended'] = True
            return f'Package {a[-1]} new suspended state: true'
        if a[1:3] == ('pm', 'unsuspend'):
            assert self.j.exists()
            self.writes.append(a)
            self.rows[a[-1]]['suspended'] = False
            return f'Package {a[-1]} new suspended state: false'
        if a[1:5] == ('cmd', 'appops', 'set', '--user'):
            assert self.j.exists()
            self.writes.append(a)
            p, op, mode = a[6], a[7], a[8]
            self.rows[p]['appops'][op] = mode
            if self.fail_on == ('appops', op, p):
                raise RuntimeError('injected appops failure')
            return ''
        if a[1:4] == ('am', 'set-standby-bucket', '--user'):
            assert self.j.exists()
            self.writes.append(a)
            p, bucket = a[5], a[6]
            self.rows[p]['bucket'] = bucket
            return ''
        if a[1:4] == ('am', 'force-stop', '--user'):
            self.writes.append(a)
            return ''
        if a[1:3] == ('pm', 'uninstall'):
            assert self.j.exists()
            self.writes.append(a)
            raise ADBCommandError(a, 1, f'User version can not delete system package [{a[-1]}]')
        raise AssertionError(a)


class AlternativeRemovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.j = Path(self.tmp.name) / 'contain.json'
        self.a = ContainmentFake()
        self.a.j = self.j

    def tearDown(self):
        self.tmp.cleanup()

    def test_adb_run_surfaces_stdout_and_stderr(self):
        adb = object.__new__(ADB)
        adb.path = sys.executable
        adb.serial = None
        with self.assertRaises(ADBCommandError) as ctx:
            adb.run('-c', 'import sys; print("User version can not delete system package [com.google.android.apps.books]"); print("err detail", file=sys.stderr); sys.exit(1)')
        self.assertEqual(ctx.exception.returncode, 1)
        self.assertIn('User version can not delete system package [com.google.android.apps.books]', str(ctx.exception))
        self.assertIn('err detail', str(ctx.exception))
        self.assertTrue(r.is_firmware_removal_refusal(str(ctx.exception)))

    def test_tcl_remove_classifies_firmware_refusal_and_reconciles(self):
        rem_j = Path(self.tmp.name) / 'remove.json'
        self.a.j = rem_j
        with self.assertRaises(r.FirmwareRemovalBlockedError) as ctx:
            r.apply(self.a, rem_j, [P])
        self.assertIn('User version can not delete system package', str(ctx.exception))
        self.assertTrue(rem_j.exists())
        # Since package was not mutated, restore cleanly reconciles and archives the pre-write journal
        res = r.restore(self.a, rem_j)
        self.assertTrue(res['restored'])
        self.assertFalse(rem_j.exists())
        self.assertTrue(self.a.rows[P]['installed'])
        self.assertEqual(self.a.rows[P]['enabled'], 3)

    def test_probe_firmware_readonly(self):
        report = c.probe_firmware(self.a, [P, Q])
        self.assertFalse(self.a.writes)
        self.assertEqual(report['build_type'], 'user')
        self.assertEqual(report['pathways']['pm_uninstall_user0'], 'blocked_on_tcl_user_build')
        self.assertEqual(report['pathways']['pm_disable_user'], 'supported_confirmed')
        self.assertEqual(report['pathways']['pm_suspend'], 'supported_in_help')
        self.assertEqual(report['pathways']['appops_background'], 'supported')
        self.assertEqual(report['pathways']['standby_bucket'], 'supported')
        self.assertTrue(report['packages'][P]['eligible'])
        self.assertEqual(report['packages'][P]['enabled'], 3)

    def test_contain_apply_and_full_restore_roundtrip(self):
        prev = c.preview(self.a, [P, Q])
        self.assertFalse(self.a.writes)
        self.assertFalse(prev['packages'][P]['planned']['disable_user'])
        self.assertTrue(prev['packages'][Q]['planned']['disable_user'])
        self.assertTrue(prev['packages'][P]['planned']['suspend'])

        applied = c.apply(self.a, self.j, [P, Q])
        self.assertTrue(applied['changed'])
        self.assertTrue(self.j.exists())
        self.assertEqual(self.a.rows[P]['enabled'], 3)
        self.assertTrue(self.a.rows[P]['suspended'])
        self.assertEqual(self.a.rows[P]['appops']['RUN_IN_BACKGROUND'], 'ignore')
        self.assertEqual(self.a.rows[P]['appops']['RUN_ANY_IN_BACKGROUND'], 'ignore')
        self.assertEqual(self.a.rows[P]['bucket'], 'restricted')
        self.assertEqual(self.a.rows[Q]['enabled'], 3)
        self.assertTrue(self.a.rows[Q]['suspended'])
        self.assertEqual(self.a.rows[Q]['bucket'], 'restricted')

        restored = c.restore(self.a, self.j)
        self.assertTrue(restored['restored'])
        self.assertFalse(self.j.exists())
        self.assertEqual(self.a.rows[P]['enabled'], 3)
        self.assertFalse(self.a.rows[P]['suspended'])
        self.assertEqual(self.a.rows[P]['appops'], {'RUN_IN_BACKGROUND': 'allow', 'RUN_ANY_IN_BACKGROUND': 'allow'})
        self.assertEqual(self.a.rows[P]['bucket'], 'active')
        self.assertEqual(self.a.rows[Q]['enabled'], 0)
        self.assertFalse(self.a.rows[Q]['suspended'])
        self.assertEqual(self.a.rows[Q]['appops'], {'RUN_IN_BACKGROUND': 'default', 'RUN_ANY_IN_BACKGROUND': 'allow'})
        self.assertEqual(self.a.rows[Q]['bucket'], 'working_set')

    def test_graceful_fallback_when_suspend_unavailable(self):
        self.a.suspend_fail = True
        applied = c.apply(self.a, self.j, [Q])
        self.assertTrue(applied['changed'])
        self.assertTrue(applied['contained'][Q]['disable_user'])
        self.assertFalse(applied['contained'][Q]['suspend'])
        self.assertIn('pm suspend unavailable', applied['contained'][Q]['suspend_note'])
        self.assertEqual(self.a.rows[Q]['enabled'], 3)
        self.assertFalse(self.a.rows[Q]['suspended'])
        self.assertEqual(self.a.rows[Q]['bucket'], 'restricted')
        c.restore(self.a, self.j)
        self.assertEqual(self.a.rows[Q]['enabled'], 0)
        self.assertEqual(self.a.rows[Q]['bucket'], 'working_set')

    def test_partial_failure_retains_journal_and_recovers(self):
        self.a.fail_on = ('appops', 'RUN_IN_BACKGROUND', Q)
        with self.assertRaises(RuntimeError):
            c.apply(self.a, self.j, [P, Q])
        self.assertTrue(self.j.exists())
        self.a.fail_on = None
        c.restore(self.a, self.j)
        self.assertEqual(self.a.rows[P]['bucket'], 'active')
        self.assertEqual(self.a.rows[Q]['enabled'], 0)
        self.assertFalse(self.a.rows[P]['suspended'])
        self.assertFalse(self.a.rows[Q]['suspended'])

    def test_reject_protected_updated_shared_and_policy(self):
        for bad in (['com.google.android.gms'], ['com.tcl.guard'], [P, P], [P + '; reboot'], list(r.REVIEW_ONLY)):
            with self.assertRaises(ValueError):
                c.apply(self.a, self.j, bad)
        for key, value in [
            ('flags', 'SYSTEM UPDATED_SYSTEM_APP'),
            ('private', 'PRIVILEGED'),
            ('path', '/data/app/X'),
            ('shared', True),
            ('policy', 'Device Policy Manager ' + P),
        ]:
            old = getattr(self.a, key)
            setattr(self.a, key, value)
            with self.assertRaises(RuntimeError):
                c.apply(self.a, self.j, [P])
            setattr(self.a, key, old)
        self.assertFalse(self.a.writes)
        self.assertFalse(self.j.exists())

    def test_journal_conflicts_and_unknown_action(self):
        folder = Path(self.tmp.name)
        (folder / 'TCL-remove-restore.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            c.operation(self.a, folder, 'contain', [P])
        (folder / 'TCL-remove-restore.json').unlink()
        (folder / 'TCL-contain-restore.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            r.operation(self.a, folder, 'remove', [P])
        with self.assertRaises(ValueError):
            c.operation(self.a, folder, 'bogus', [P])

    def test_wrong_device_and_version_pin_block_restore(self):
        c.apply(self.a, self.j, [P])
        self.a.serial = 'different'
        with self.assertRaises(RuntimeError):
            c.restore(self.a, self.j)
        self.a.serial = 'fixture'
        self.a.version = '999999'
        with self.assertRaises(RuntimeError):
            c.restore(self.a, self.j)
        self.assertTrue(self.j.exists())


if __name__ == '__main__':
    unittest.main()
